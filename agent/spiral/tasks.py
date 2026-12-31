"""MaaFramework CustomAction bindings for Visionary Spiral."""

import json
from pathlib import Path
import re
import time
from typing import Callable, Optional

import cv2

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

from .battle_script import execute_turn, load_preset
from .card_matcher import load_card_config, match_offered_cards
from .card_priority import CardRef, decide_card_action
from .coords import (
    ACTIVE_CARD_SLOT_ROIS,
    BAG_ACTIVE_DESC_ROIS,
    BAG_ACTIVE_TITLE_ROIS,
    BAG_SCROLL_SWIPE,
    BAG_STORAGE_CARD_POINTS,
    BAG_STORAGE_DESC_ROIS,
    BAG_STORAGE_TITLE_ROIS,
    CARD_CHOICE_POINTS,
    CARD_OPTION_DESC_ROIS,
    CARD_OPTION_TITLE_ROIS,
    CARD_REFRESH_POINTS,
    CLICK_POINTS,
    DISCARD_EXISTING_CARD_POINTS,
    EXISTING_CARD_POINTS,
    FORK_OPTION_POINTS,
    MAP_HP_BAR_SEGMENTS,
    MAP_HP_BAR_Y,
    REPLACE_CARD_DESC_ROIS,
    REPLACE_CARD_TITLE_ROIS,
    REST_OPTION_POINTS,
    STORAGE_CARD_SLOT_ROIS,
)
from .state import SpiralConfig, SpiralState

_STATE = SpiralState()


def _parse_params(argv: CustomAction.RunArg) -> dict:
    raw = getattr(argv, "custom_action_param", None)
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _make_click(context: Context) -> Callable[[int, int], None]:
    def _click(x: int, y: int) -> None:
        context.tasker.controller.post_click(int(x), int(y)).wait()

    return _click


def _apply_card_decision(
    click: Callable[[int, int], None],
    state: SpiralState,
    offered: list[Optional[CardRef]],
    decision,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> None:
    if decision.action == "refresh":
        indices = (
            decision.refresh_indices
            if decision.refresh_indices is not None
            else range(len(CARD_REFRESH_POINTS))
        )
        for idx in indices:
            click(*CARD_REFRESH_POINTS[idx])
            sleep_fn(0.8)
        return

    if decision.action == "discard":
        click(*CLICK_POINTS["discard_cards_btn"])
        sleep_fn(1.0)
        return

    assert decision.offered_index is not None
    card = offered[decision.offered_index]
    click(*CARD_CHOICE_POINTS[decision.offered_index])
    sleep_fn(1.0)

    if decision.action == "store":
        click(*CLICK_POINTS["store_card_btn"])
        sleep_fn(1.0)
        for i, existing in enumerate(state.storage_cards):
            if existing is None:
                state.storage_cards[i] = card
                break
        return

    click(*CLICK_POINTS["activate_card_btn"])
    sleep_fn(1.0)
    if card is not None and card.pool == 0 and card.rank == 0:
        state.morale_acquired = True

    if decision.action == "activate":
        for i, existing in enumerate(state.active_cards):
            if existing is None:
                state.active_cards[i] = card
                break
    elif decision.action == "replace" and decision.replace_index is not None:
        click(*EXISTING_CARD_POINTS[decision.replace_index])
        sleep_fn(0.8)
        click(*DISCARD_EXISTING_CARD_POINTS[decision.replace_index])
        sleep_fn(1.2)
        state.active_cards[decision.replace_index] = card


@AgentServer.custom_action("SpiralResetState")
class SpiralResetStateAction(CustomAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        params = _parse_params(argv)
        cfg = _STATE.config
        if "start_floor" in params:
            cfg.start_floor = int(params["start_floor"])
        if "exit_policy" in params:
            cfg.exit_policy = str(params["exit_policy"])
        if "stop_policy" in params:
            cfg.stop_policy = str(params["stop_policy"])
        if "rest_choice_index" in params:
            cfg.rest_choice_index = int(params["rest_choice_index"])
        if "fork_choice_index" in params:
            cfg.fork_choice_index = int(params["fork_choice_index"])
        if "non_repeatable_pools" in params:
            cfg.non_repeatable_pools = [int(x) for x in params["non_repeatable_pools"]]
        if "mob_preset" in params:
            cfg.mob_preset = str(params["mob_preset"])
        if "boss_presets" in params:
            cfg.boss_presets = [str(x) for x in params["boss_presets"]]
        _STATE.reset_run()
        return True


@AgentServer.custom_action("SpiralForkAction")
class SpiralForkAction(CustomAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        _STATE.finish_battle_if_pending()
        params = _parse_params(argv)
        idx = int(params.get("fork_choice_index", _STATE.config.fork_choice_index))
        idx = max(0, min(idx, len(FORK_OPTION_POINTS) - 1))
        click = _make_click(context)
        click(*FORK_OPTION_POINTS[idx])
        time.sleep(1.5)
        return True


def _read_bag_row_ocr(context: Context, image, title_rois, desc_rois) -> list[str]:
    texts: list[str] = []
    for tr, dr in zip(title_rois, desc_rois):
        title = _run_ocr_text(context, image, tr)
        desc = _run_ocr_text(context, image, dr)
        texts.append(f"{title}\n{desc}".strip())
    return texts


def activate_stored_boss_cards(
    context: Context,
    click: Callable[[int, int], None],
    state: SpiralState,
    card_config=None,
    already_open: bool = False,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[CardRef]:
    """Open 持有卡片 and activate the best stored Pool 5 boss cards (multihit + res down)."""
    if card_config is None:
        card_config = load_card_config("cards_default")

    if not already_open:
        click(*CLICK_POINTS["held_cards_btn"])
        sleep_fn(1.2)

    def _boss_category(card: CardRef) -> str:
        return "multihit" if card.rank < 10 else "res_down"

    activated: list[CardRef] = []
    for _ in range(4):
        # 1. Inspect active row (发动中) at top of modal.
        top_img = context.tasker.controller.post_screencap().wait().get()
        active_texts = _read_bag_row_ocr(context, top_img, BAG_ACTIVE_TITLE_ROIS, BAG_ACTIVE_DESC_ROIS)
        active_cards = match_offered_cards(active_texts, card_config)
        active_count = sum(1 for t in active_texts if t)
        active_boss_cats = {
            _boss_category(c) for c in active_cards if c is not None and c.pool == 5
        }
        print(f"[SpiralBag] active_count={active_count} active_texts={active_texts}")

        # 2. Scroll down and inspect storage row (储备).
        x1, y1, x2, y2, dur = BAG_SCROLL_SWIPE
        context.tasker.controller.post_swipe(x1, y1, x2, y2, dur).wait()
        sleep_fn(0.8)
        bot_img = context.tasker.controller.post_screencap().wait().get()
        storage_texts = _read_bag_row_ocr(context, bot_img, BAG_STORAGE_TITLE_ROIS, BAG_STORAGE_DESC_ROIS)
        storage_cards = match_offered_cards(storage_texts, card_config)
        print(f"[SpiralBag] storage_texts={storage_texts}")

        # 3. Pick the best stored Pool 5 card whose category isn't already active
        # (at most one best multihit + one best res down).
        candidates = [
            (idx, card)
            for idx, card in enumerate(storage_cards)
            if card is not None and card.pool == 5 and _boss_category(card) not in active_boss_cats
        ]
        if not candidates:
            break

        best_idx, best_card = min(candidates, key=lambda pair: pair[1].base_score())
        print(f"[SpiralBag] Activating storage[{best_idx}]={best_card}")
        click(*BAG_STORAGE_CARD_POINTS[best_idx])
        sleep_fn(1.0)
        click(*CLICK_POINTS["bag_activate_btn"])
        sleep_fn(1.0)

        # If all 4 active slots are already occupied, replace the lowest-priority
        # non-Pool-5 card (e.g. weakest crystal drop tier first).
        if active_count >= 4:
            replace_candidates = [
                (i, c) for i, c in enumerate(active_cards) if c is None or c.pool != 5
            ]
            if not replace_candidates:
                break
            replace_idx, rep_card = max(
                replace_candidates,
                key=lambda pair: (10000 if pair[1] is None else pair[1].base_score(), pair[0]),
            )
            print(f"[SpiralBag] Active slots full — replacing slot [{replace_idx}] ({rep_card})")
            click(*EXISTING_CARD_POINTS[replace_idx])
            sleep_fn(0.8)
            click(*DISCARD_EXISTING_CARD_POINTS[replace_idx])
            sleep_fn(1.2)

        # Wait for the 发动XXX banner + auto-return to top of 附加效果卡牌列表.
        sleep_fn(2.5)
        activated.append(best_card)

    click(*CLICK_POINTS["held_cards_close_btn"])
    sleep_fn(0.8)
    return activated


def _read_map_auto_state(context: Context, image=None) -> str:
    """Return 'off', 'on', 'bar', or 'unknown' from the top map auto controls."""
    img = image if image is not None else context.tasker.controller.post_screencap().wait().get()
    bar_text = _run_ocr_text(context, img, (540, 30, 115, 55)).replace(" ", "").upper()
    if "NORMAL" in bar_text or "FULL" in bar_text:
        return "bar"
    pill_text = _run_ocr_text(context, img, (400, 30, 130, 55)).replace(" ", "").upper()
    if "OFF" in pill_text:
        return "off"
    if "ON" in pill_text:
        return "on"
    return "unknown"


def _ensure_map_auto_paused(context: Context, click: Callable[[int, int], None], retries: int = 3) -> bool:
    """Click map_auto_toggle to reach verified 'off' (collapsing expanded 'bar' too)."""
    unknown_count = 0
    for _ in range(retries):
        state = _read_map_auto_state(context)
        if state == "off":
            return True
        if state in ("on", "bar"):
            unknown_count = 0
            click(*CLICK_POINTS["map_auto_toggle"])
            time.sleep(0.8)
            continue
        unknown_count += 1
        # If pill OCR stayed 'unknown' while 能量 is visible, probe toggle once instead of sleeping blindly.
        if unknown_count == 2:
            click(*CLICK_POINTS["map_auto_toggle"])
            time.sleep(0.8)
            continue
        time.sleep(0.5)
    return _read_map_auto_state(context) == "off"


def _resume_map_auto_normal(context: Context, click: Callable[[int, int], None]) -> None:
    """Resume map AUTO NORMAL without blindly toggling the wrong state."""
    state = _read_map_auto_state(context)
    if state == "on":
        return
    if state == "off":
        click(*CLICK_POINTS["map_auto_toggle"])
        time.sleep(0.5)
    if _read_map_auto_state(context) == "bar":
        click(*CLICK_POINTS["map_auto_normal"])
        time.sleep(0.4)


_ENERGY_RE = re.compile(r"(\d+)\s*/\s*(\d+)")


def _check_energy_empty(context: Context, image=None) -> Optional[bool]:
    """Return True if 0/X, False if cur > 0, or None if OCR is unreadable."""
    img = image if image is not None else context.tasker.controller.post_screencap().wait().get()
    energy_text = _run_ocr_text(context, img, (175, 25, 155, 50))
    print(f"[SpiralHP] Energy check: '{energy_text}' (policy={_STATE.config.exit_policy})", flush=True)
    m = _ENERGY_RE.search(energy_text)
    if m is not None:
        return int(m.group(1)) == 0
    if energy_text.strip() == "0":
        return True
    return None


@AgentServer.custom_action("SpiralRestAction")
class SpiralRestAction(CustomAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        _STATE.finish_battle_if_pending()
        if _STATE.should_stop_at_rest():
            context.override_next(argv.node_name, ["SpiralStop"])
            return True

        params = _parse_params(argv)
        idx = int(params.get("rest_choice_index", _STATE.config.rest_choice_index))
        idx = max(0, min(idx, len(REST_OPTION_POINTS) - 1))
        click = _make_click(context)
        click(*REST_OPTION_POINTS[idx])
        _STATE.next_battle_is_boss = True
        time.sleep(2.0)

        # Pause map auto (verified AUTO OFF) before opening 持有卡片 so the
        # party doesn't keep walking into the boss room during prep.
        if not _ensure_map_auto_paused(context, click):
            print("[SpiralRest] Could not verify map AUTO OFF -> aborting bag swap to retry", flush=True)
            context.override_next(argv.node_name, ["SpiralLoop"])
            return True
        print("[SpiralRest] Map auto confirmed AUTO OFF, activating stored boss cards...", flush=True)
        activated = activate_stored_boss_cards(context, click, _STATE)
        print(f"[SpiralRest] Activated stored boss cards: {activated}", flush=True)
        morale_status = "AVAILABLE (士气已就绪)" if _STATE.morale_acquired else "NOT available (未获得士气)"
        print(f"[SpiralRest] Morale status before boss: {morale_status}", flush=True)
        focus_node = "SpiralMoraleReady" if _STATE.morale_acquired else "SpiralMoraleMissing"
        context.run_task(focus_node)
        return True


@AgentServer.custom_action("SpiralRestContinueAction")
class SpiralRestContinueAction(CustomAction):
    """Resume map auto (NORMAL) after rest-stop prep to walk into the boss room."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        click = _make_click(context)
        _resume_map_auto_normal(context, click)
        print("[SpiralRest] Resumed map auto (NORMAL) -> walking into boss room", flush=True)
        return True


def read_map_hp_details(image) -> tuple[int, list[int]]:
    """Return ``(median_hp_pct, per_ally_pcts)`` from the 6 map HP bars at y=685."""
    if image is None or len(getattr(image, "shape", ())) < 3:
        return -1, []
    h, w = image.shape[:2]
    if h <= MAP_HP_BAR_Y or w < MAP_HP_BAR_SEGMENTS[-1][1]:
        return -1, []
    row = image[MAP_HP_BAR_Y].astype("int16")
    pcts: list[int] = []
    for x0, x1 in MAP_HP_BAR_SEGMENTS:
        seg = row[x0:x1]
        filled = (seg.max(axis=1) > 120) & ((seg.max(axis=1) - seg.min(axis=1)) > 20)
        pcts.append(int(round(float(filled.mean()) * 100)))
    ordered = sorted(pcts)
    return ordered[len(ordered) // 2], pcts


def _evaluate_map_exit(
    context: Context,
    click: Callable[[int, int], None],
    node_name: str,
    already_paused: bool = False,
) -> bool:
    """Single source of truth for map energy + HP exit evaluation."""
    if not _STATE.energy_empty:
        is_empty = _check_energy_empty(context)
        if is_empty is None:
            if already_paused:
                _resume_map_auto_normal(context, click)
            return False  # keep hp_check_pending True
        if is_empty:
            _STATE.record_energy_empty()
        else:
            _STATE.hp_check_pending = False
            if already_paused:
                _resume_map_auto_normal(context, click)
            return True

    if _STATE.config.exit_policy == "on_empty" or _STATE.should_exit_run():
        print("[SpiralHP] Exit condition met -> routing to SpiralExitRun", flush=True)
        context.override_next(node_name, ["SpiralExitRun"])
        return True

    if not _STATE.config.exit_policy.startswith("hp_"):
        _STATE.hp_check_pending = False
        if already_paused:
            _resume_map_auto_normal(context, click)
        return True

    if not already_paused:
        print("[SpiralHP] Energy empty — pausing map auto to inspect HP bars...", flush=True)
        if not _ensure_map_auto_paused(context, click):
            print("[SpiralHP] Failed to verify map AUTO OFF -> keeping hp_check_pending=True", flush=True)
            return False

    def _poll_hp_once() -> tuple[int, list[int], int]:
        hp_val, allies = -1, []
        zero_ok = 0
        for attempt in range(5):
            time.sleep(1.2 if attempt == 0 else 0.75)
            img = context.tasker.controller.post_screencap().wait().get()
            hp_val, allies = read_map_hp_details(img)
            spread = (max(allies) - min(allies)) if allies else 0
            if hp_val > 0 and spread <= 15:
                break
            if hp_val == 0 and spread <= 5 and _read_map_auto_state(context, img) == "off":
                # Guard against fork/transition screens that hide both HP bars and 菜单.
                menu_detail = context.run_recognition("SpiralOpenRetreatMenu", img)
                if menu_detail is not None and getattr(menu_detail, "hit", False):
                    zero_ok += 1
                    if zero_ok >= 2:
                        break
                else:
                    zero_ok = 0
            else:
                zero_ok = 0
            print(
                f"[SpiralHP] Attempt {attempt + 1} read HP={hp_val}% allies={allies} "
                f"(spread={spread}, auto_off_zero={zero_ok}) — retrying...",
                flush=True,
            )
        return (hp_val, allies, zero_ok)

    hp_pct, ally_pcts, zero_with_auto_off = _poll_hp_once()
    if hp_pct < 0 or (hp_pct == 0 and zero_with_auto_off < 2):
        # One 0.5s AUTO ON -> AUTO OFF nudge moves past brief hidden-HUD zones
        # without risking another full fight before re-checking HP.
        print("[SpiralHP] HP bars/菜单 still hidden -> nudging AUTO ON 0.5s then OFF...", flush=True)
        _resume_map_auto_normal(context, click)
        time.sleep(0.5)
        if _ensure_map_auto_paused(context, click):
            hp_pct, ally_pcts, zero_with_auto_off = _poll_hp_once()

    if hp_pct < 0 or (hp_pct == 0 and zero_with_auto_off < 2):
        print(
            f"[SpiralHP] Ignoring HP={hp_pct}% after retries (transition/bars hidden) "
            "-> resuming AUTO NORMAL",
            flush=True,
        )
        _resume_map_auto_normal(context, click)
        return False

    _STATE.hp_check_pending = False
    print(
        f"[SpiralHP] Map HP={hp_pct}% allies={ally_pcts} "
        f"policy={_STATE.config.exit_policy} energy_empty={_STATE.energy_empty}",
        flush=True,
    )
    _STATE.check_hp_exit(hp_pct)
    if _STATE.should_exit_run():
        print(f"[SpiralHP] EXIT TRIGGERED ({hp_pct}% <= threshold) -> routing to SpiralExitRun", flush=True)
        context.override_next(node_name, ["SpiralExitRun"])
        return True
    print(f"[SpiralHP] HP OK ({hp_pct}%) -> resuming AUTO NORMAL", flush=True)
    _resume_map_auto_normal(context, click)
    return True


@AgentServer.custom_action("SpiralMapCheckHPAction")
class SpiralMapCheckHPAction(CustomAction):
    """After a battle returns to the map (能量 visible), evaluate energy/HP exit."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        _STATE.finish_battle_if_pending()
        if not _STATE.hp_check_pending:
            print("[SpiralHP] Post-battle check skipped (hp_check_pending=False)", flush=True)
            return True
        ok = _evaluate_map_exit(context, _make_click(context), argv.node_name, already_paused=False)
        if not ok and _STATE.energy_empty and _STATE.hp_check_pending:
            # Retry during the ~15s corridor instead of dropping back to SpiralLoop (which has no SpiralMapCheckHP).
            context.override_next(argv.node_name, ["SpiralMapCheckHP", "SpiralLoop"])
        return True


@AgentServer.custom_action("SpiralMapAutoOffAction")
class SpiralMapAutoOffAction(CustomAction):
    """Evaluate energy/HP exit when AUTO OFF appears on the map, else resume."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        _STATE.finish_battle_if_pending()
        _evaluate_map_exit(context, _make_click(context), argv.node_name, already_paused=True)
        return True


def _is_combat_auto_on(image) -> bool:
    """True when combat AUTO ON pill at (245, 42) is bright magenta."""
    if image is None or len(getattr(image, "shape", ())) < 3:
        return False
    h, w = image.shape[:2]
    if h < 60 or w < 295:
        return False
    roi = image[25:60, 195:295]
    mean_bgr = roi.mean(axis=(0, 1))
    g, r = float(mean_bgr[1]), float(mean_bgr[2])
    return r > 155.0 and (r - g) > 60.0


def _save_boss_debug_image(image, label: str) -> None:
    """Save a lightweight PNG under logs/spiral_debug/ for diagnosing boss fights."""
    if image is None:
        return
    try:
        import cv2

        out_dir = Path(__file__).resolve().parent.parent.parent / "logs" / "spiral_debug"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{label}.png"
        cv2.imwrite(str(out_path), image)
        print(f"[SpiralDebug] saved {out_path}", flush=True)
    except Exception as exc:
        print(f"[SpiralDebug] failed to save {label}: {exc}", flush=True)


@AgentServer.custom_action("SpiralBossKillAutoAction")
class SpiralBossKillAutoAction(CustomAction):
    """Turn off combat AUTO ON immediately when entering a boss fight."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        if not _STATE.next_battle_is_boss:
            time.sleep(1.0)
            return True
        img = context.tasker.controller.post_screencap().wait().get()
        if _is_combat_auto_on(img):
            _STATE.in_battle = True
            _save_boss_debug_image(img, f"boss_{int(time.time())}_entry_auto_on")
            print("[SpiralBoss] Combat AUTO ON detected on boss entry -> clicking OFF (245, 42)", flush=True)
            context.tasker.controller.post_click(*CLICK_POINTS["auto_toggle"]).wait()
            time.sleep(0.4)
        return True


def _is_start_action_pink(img) -> bool:
    """True when the bottom-right 开始行动 button is actually bright pink (live), not gray/dimmed/hidden.

    Verified on real CN 1280x720 captures: live pink button = ~9985 px;
    gray button during OD or mid-laser animation = 0 px.
    """
    if img is None:
        return False
    roi = img[530:685, 1115:1270]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    pink = (
        (hsv[:, :, 0] >= 145)
        & (hsv[:, :, 0] <= 175)
        & (hsv[:, :, 1] >= 100)
        & (hsv[:, :, 2] >= 180)
    )
    return int(pink.sum()) >= 3000


def _is_command_select(context: Context, img) -> bool:
    """True when HBR is in the live COMMAND_SELECT state (bright pink 开始行动 button + OCR)."""
    if not _is_start_action_pink(img):
        return False
    ready_detail = context.run_recognition("SpiralBattleReady", img)
    return bool(ready_detail is not None and getattr(ready_detail, "hit", False))


def _wait_for_battle_ready(
    context: Context,
    timeout: float = 45.0,
    poll: float = 0.5,
) -> tuple[str, object]:
    """Wait until COMMAND_SELECT ('ready'), battle end ('ended' x2), or wipe ('wiped').

    Returns ``(status, matched_image)`` so debug captures record the exact frame
    that triggered the transition.
    """
    deadline = time.time() + timeout
    end_streak = 0
    last_img = None
    while time.time() < deadline:
        img = context.tasker.controller.post_screencap().wait().get()
        last_img = img
        if _STATE.next_battle_is_boss and _is_combat_auto_on(img):
            print("[SpiralBattle] Combat AUTO ON detected -> clicking OFF (245, 42)", flush=True)
            context.tasker.controller.post_click(*CLICK_POINTS["auto_toggle"]).wait()
            time.sleep(0.4)
            continue
        end_detail = context.run_recognition("SpiralBattleEnd", img)
        if end_detail is not None and getattr(end_detail, "hit", False):
            end_streak += 1
            if end_streak >= 2:
                best = getattr(end_detail, "best_result", None)
                text = getattr(best, "text", "") if best is not None else ""
                print(f"[SpiralBattle] Confirmed end screen OCR='{text}'", flush=True)
                return ("ended", img)
        else:
            end_streak = 0
        for wipe_node in ("SpiralRetreatScoreContinue", "SpiralRunEnded"):
            w_detail = context.run_recognition(wipe_node, img)
            if w_detail is not None and getattr(w_detail, "hit", False):
                print(f"[SpiralBattle] Wipe/end screen matched '{wipe_node}'", flush=True)
                return ("wiped", img)
        cont_detail = context.run_recognition("SpiralClickContinue", img)
        if cont_detail is not None and getattr(cont_detail, "hit", False):
            best = getattr(cont_detail, "best_result", None)
            box = getattr(best, "box", None)
            if isinstance(box, (list, tuple)) and len(box) == 4:
                cx, cy = int(box[0] + box[2] / 2), int(box[1] + box[3] / 2)
            elif box is not None and hasattr(box, "x"):
                cx, cy = int(box.x + box.w / 2), int(box.y + box.h / 2)
            else:
                cx, cy = 640, 500
            print(f"[SpiralBattle] Clicked through SpiralClickContinue ({cx}, {cy})", flush=True)
            context.tasker.controller.post_click(cx, cy).wait()
            time.sleep(0.8)
            continue
        if _is_command_select(context, img):
            return ("ready", img)
        time.sleep(poll)
    return ("timeout", last_img)


def _wait_for_turn_executing(
    context: Context,
    timeout: float = 5.0,
    poll: float = 0.35,
    min_miss_streak: int = 2,
) -> tuple[bool, object]:
    """Wait for the COMMAND_SELECT -> ACTION_EXECUTING falling edge."""
    deadline = time.time() + timeout
    miss_streak = 0
    last_img = None
    while time.time() < deadline:
        img = context.tasker.controller.post_screencap().wait().get()
        last_img = img
        if not _is_command_select(context, img):
            miss_streak += 1
            if miss_streak >= min_miss_streak:
                return (True, img)
        else:
            miss_streak = 0
        time.sleep(poll)
    return (False, last_img)


@AgentServer.custom_action("SpiralBattleAction")
class SpiralBattleAction(CustomAction):
    """Execute scripted turns if configured, otherwise hand off to AUTO-FULL."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        _STATE.in_battle = True
        params = _parse_params(argv)
        if not _STATE.next_battle_is_boss and not params.get("force_boss"):
            context.override_next(
                argv.node_name,
                ["SpiralBattleEnd", "[JumpBack]Auto", "SpiralWaitBattleEnd"],
            )
            return True
        preset_name = params.get("preset") or _STATE.current_preset_name()
        preset = load_preset(preset_name)
        click = _make_click(context)
        party_order = [1, 2, 3, 4, 5, 6]

        if preset.turns:
            run_tag = f"boss_{int(time.time())}"
            print(f"[SpiralBattle] Running preset '{preset.name}' ({len(preset.turns)} steps, tag={run_tag})", flush=True)

        current_step_num = 0

        def _wait_command_select_edge(timeout_s: float) -> str:
            # Wait for od_before / persona_swap to hide 开始行动 first (consistent
            # min_miss_streak=2), then wait for COMMAND_SELECT to return.
            left, _ = _wait_for_turn_executing(context, timeout=2.5, poll=0.25, min_miss_streak=2)
            if not left:
                print(
                    f"[SpiralBattle] Warning: Step {current_step_num} mid-turn action did not hide 开始行动 within 2.5s",
                    flush=True,
                )
            st, snap = _wait_for_battle_ready(context, timeout=timeout_s)
            if st != "ready" and snap is not None:
                _save_boss_debug_image(snap, f"{run_tag}_step{current_step_num}_mid_{st}")
            return st

        def _snap_screen():
            return context.tasker.controller.post_screencap().wait().get()

        def _is_od_menu_open() -> bool:
            img = _snap_screen()
            txt = _run_ocr_text(context, img, [520, 595, 240, 80])
            return "取消" in txt

        ended_early = False
        wiped = False
        timed_out = False
        for idx, turn in enumerate(preset.turns):
            current_step_num = idx + 1
            status, snap = _wait_for_battle_ready(context, timeout=45.0)
            if snap is not None:
                _save_boss_debug_image(snap, f"{run_tag}_step{idx + 1}_{status}")
            if status == "ended":
                print(f"[SpiralBattle] Battle ended before step {idx + 1}", flush=True)
                ended_early = True
                break
            if status == "wiped":
                print(f"[SpiralBattle] Party wiped before step {idx + 1} -> settling run", flush=True)
                wiped = True
                break
            if status == "timeout":
                print(
                    f"[SpiralBattle] Timed out waiting for 开始行动 before step {idx + 1} "
                    f"-> fallback={preset.fallback}",
                    flush=True,
                )
                timed_out = True
                break
            print(
                f"[SpiralBattle] Step {idx + 1}/{len(preset.turns)} "
                f"od_before={turn.od_before} party={party_order}",
                flush=True,
            )
            turn_res = execute_turn(
                turn=turn,
                party_order=party_order,
                click=click,
                sleep_fn=time.sleep,
                wait_ready=_wait_command_select_edge,
                snap_fn=_snap_screen,
                is_od_menu_open=_is_od_menu_open,
            )
            if turn_res == "ended":
                print(f"[SpiralBattle] Battle ended during step {idx + 1}", flush=True)
                ended_early = True
                break
            if turn_res == "wiped":
                print(f"[SpiralBattle] Party wiped during step {idx + 1} -> settling run", flush=True)
                wiped = True
                break
            if turn_res != "ok":
                _save_boss_debug_image(_snap_screen(), f"{run_tag}_step{idx + 1}_{turn_res}")
                print(
                    f"[SpiralBattle] Step {idx + 1} stopped cleanly (status={turn_res}, party={party_order})",
                    flush=True,
                )
                timed_out = True
                break
            executing, exec_snap = _wait_for_turn_executing(context, timeout=5.0)
            if not executing:
                if exec_snap is not None:
                    _save_boss_debug_image(exec_snap, f"{run_tag}_step{idx + 1}_not_submitted")
                print(
                    f"[SpiralBattle] Step {idx + 1} stayed in COMMAND_SELECT after start_action "
                    f"-> stopping cleanly",
                    flush=True,
                )
                timed_out = True
                break
            print(f"[SpiralBattle] Step {idx + 1} entered ACTION_EXECUTING -> party={party_order}", flush=True)

        if preset.turns and not ended_early and not wiped and not timed_out and preset.fallback == "stop":
            final_status, final_snap = _wait_for_battle_ready(context, timeout=45.0)
            if final_snap is not None:
                _save_boss_debug_image(final_snap, f"{run_tag}_final_{final_status}")
            if final_status == "ended":
                print("[SpiralBattle] Boss defeated after final step -> continuing run", flush=True)
                ended_early = True
            elif final_status == "wiped":
                print("[SpiralBattle] Party wiped after final step -> settling run", flush=True)
                wiped = True
            else:
                print(
                    f"[SpiralBattle] Boss did not end after final step (status={final_status}) "
                    "-> stopping for manual takeover",
                    flush=True,
                )

        if wiped:
            context.override_next(argv.node_name, ["[JumpBack]SpiralRetreatScoreContinue", "SpiralRunEnded"])
        elif ended_early:
            context.override_next(argv.node_name, ["SpiralBattleEnd", "SpiralWaitBattleEnd"])
        elif preset.fallback == "auto_full":
            context.override_next(argv.node_name, ["SpiralBattleEnd", "[JumpBack]Auto", "SpiralWaitBattleEnd"])
        elif preset.fallback == "auto_normal":
            click(*CLICK_POINTS["auto_toggle"])
            time.sleep(0.5)
            click(*CLICK_POINTS["auto_normal"])
            context.override_next(argv.node_name, ["SpiralWaitBattleEnd"])
        else:
            context.override_next(argv.node_name, ["SpiralStop"])
        return True


@AgentServer.custom_action("SpiralBattleFinishedAction")
class SpiralBattleFinishedAction(CustomAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        _STATE.finish_battle_if_pending()
        if _STATE.should_exit_run():
            context.override_next(argv.node_name, ["SpiralExitRun"])
            return True
        # Tap empty space to advance past the 奖励 screen cleanly.
        context.tasker.controller.post_click(*CLICK_POINTS["spiral_empty"]).wait()
        time.sleep(0.6)
        return True


def _run_ocr_text(context: Context, image, roi) -> str:
    detail = context.run_recognition(
        "SpiralCardOCR",
        image,
        pipeline_override={"SpiralCardOCR": {"roi": list(roi)}},
    )
    text = ""
    if detail is not None:
        for item in getattr(detail, "all_results", None) or []:
            t = getattr(item, "text", "")
            if t:
                text += t
        if not text and getattr(detail, "best_result", None) is not None:
            text = getattr(detail.best_result, "text", "") or ""
    return text


def _read_offered_cards_ocr(context: Context, image, card_config) -> list[Optional[CardRef]]:
    texts: list[str] = []
    for title_roi, desc_roi in zip(CARD_OPTION_TITLE_ROIS, CARD_OPTION_DESC_ROIS):
        title = _run_ocr_text(context, image, title_roi)
        desc = _run_ocr_text(context, image, desc_roi)
        texts.append(f"{title}\n{desc}".strip())
    print(f"[SpiralCard] OCR texts: {texts}")
    return match_offered_cards(texts, card_config)


@AgentServer.custom_action("SpiralReplaceCardAction")
class SpiralReplaceCardAction(CustomAction):
    """Fallback handler for the full-4-slots replacement modal.

    OCRs all 4 active cards on screen and discards the lowest-priority one
    (Pool 5 before Pool 0; unknown cards first) so mid-run restarts never stall.
    """

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        click = _make_click(context)
        card_config = load_card_config("cards_default")
        img = context.tasker.controller.post_screencap().wait().get()
        texts = _read_bag_row_ocr(context, img, REPLACE_CARD_TITLE_ROIS, REPLACE_CARD_DESC_ROIS)
        cards = match_offered_cards(texts, card_config)
        print(f"[SpiralReplace] OCR texts: {texts}")
        print(f"[SpiralReplace] cards: {cards}")

        def _drop_priority(idx: int) -> tuple[int, int]:
            c = cards[idx]
            if c is None:
                return (10000, idx)
            return (c.base_score(), idx)

        replace_idx = max(range(len(cards)), key=_drop_priority)
        print(f"[SpiralReplace] Replacing slot [{replace_idx}] ({cards[replace_idx]})")
        click(*EXISTING_CARD_POINTS[replace_idx])
        time.sleep(0.8)
        click(*DISCARD_EXISTING_CARD_POINTS[replace_idx])
        time.sleep(1.2)
        _STATE.active_cards = list(cards[:4])
        _STATE.active_cards[replace_idx] = None
        return True


@AgentServer.custom_action("SpiralCardAction")
class SpiralCardAction(CustomAction):
    """Card-selection hook using live CN OCR keyword rules."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        _STATE.finish_battle_if_pending()
        click = _make_click(context)
        if _STATE.should_exit_run() or (
            _STATE.energy_empty and _STATE.config.exit_policy == "on_empty"
        ):
            print("[SpiralCard] Exit already requested -> discarding card and returning to SpiralExitRun", flush=True)
            click(*CLICK_POINTS["discard_cards_btn"])
            time.sleep(1.0)
            context.override_next(argv.node_name, ["SpiralExitRun"])
            return True
        params = _parse_params(argv)
        card_config = load_card_config(params.get("card_config", "cards_default"))

        raw_offered = params.get("offered")
        if raw_offered is None:
            img = context.tasker.controller.post_screencap().wait().get()
            # When energy is empty and policy is hp_*, read HP directly off the stationary
            # card screen — no map-pause race needed!
            if _STATE.energy_empty and _STATE.config.exit_policy.startswith("hp_"):
                hp_pct, ally_pcts = read_map_hp_details(img)
                spread = (max(ally_pcts) - min(ally_pcts)) if ally_pcts else 0
                if hp_pct >= 0 and spread <= 15:
                    _STATE.hp_check_pending = False
                    print(
                        f"[SpiralHP] Card screen HP={hp_pct}% allies={ally_pcts} "
                        f"policy={_STATE.config.exit_policy}",
                        flush=True,
                    )
                    _STATE.check_hp_exit(hp_pct)
                    if _STATE.should_exit_run():
                        print(
                            f"[SpiralHP] EXIT TRIGGERED on card screen ({hp_pct}% <= threshold) "
                            "-> discarding and routing to SpiralExitRun",
                            flush=True,
                        )
                        click(*CLICK_POINTS["discard_cards_btn"])
                        time.sleep(1.0)
                        context.override_next(argv.node_name, ["SpiralExitRun"])
                        return True
            offered = _read_offered_cards_ocr(context, img, card_config)
        else:
            offered = [
                CardRef(pool=int(c["pool"]), rank=int(c["rank"]), single_use=bool(c.get("single_use", False)))
                if c is not None
                else None
                for c in raw_offered
            ]

        print(f"[SpiralCard] round 1 offered: {offered} | active: {_STATE.active_cards}")
        decision = decide_card_action(
            active=_STATE.active_cards,
            storage=_STATE.storage_cards,
            offered=offered,
            search_round=1,
            non_repeatable_pools=card_config.non_repeatable_pools or _STATE.config.non_repeatable_pools,
        )
        print(f"[SpiralCard] round 1 decision: {decision}")
        _apply_card_decision(click, _STATE, offered, decision)
        if decision.action == "refresh":
            time.sleep(1.2)
            img2 = context.tasker.controller.post_screencap().wait().get()
            offered2 = _read_offered_cards_ocr(context, img2, card_config)
            print(f"[SpiralCard] round 2 offered: {offered2}")
            decision2 = decide_card_action(
                active=_STATE.active_cards,
                storage=_STATE.storage_cards,
                offered=offered2,
                search_round=2,
                non_repeatable_pools=card_config.non_repeatable_pools or _STATE.config.non_repeatable_pools,
            )
            print(f"[SpiralCard] round 2 decision: {decision2}")
            _apply_card_decision(click, _STATE, offered2, decision2)
        return True
