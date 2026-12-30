"""MaaFramework CustomAction bindings for Visionary Spiral."""

import json
import time
from typing import Callable, Optional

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
    state.boss_swap_pending = False
    return activated


@AgentServer.custom_action("SpiralRestAction")
class SpiralRestAction(CustomAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        if _STATE.should_stop_at_rest():
            context.override_next(argv.node_name, ["SpiralStop"])
            return True

        params = _parse_params(argv)
        idx = int(params.get("rest_choice_index", _STATE.config.rest_choice_index))
        idx = max(0, min(idx, len(REST_OPTION_POINTS) - 1))
        click = _make_click(context)
        click(*REST_OPTION_POINTS[idx])
        _STATE.next_battle_is_boss = True
        _STATE.boss_swap_pending = True
        time.sleep(2.0)

        # Turn off map AUTO-FULL before walking into the boss room so the game
        # pauses at 开始行动 and lets the scripted boss rotation run cleanly.
        click(*CLICK_POINTS["map_auto_toggle"])
        time.sleep(0.5)
        click(*CLICK_POINTS["map_auto_normal"])
        time.sleep(0.5)
        print("[SpiralRest] Switched map auto to NORMAL and flagged boss_swap_pending=True")
        activated = activate_stored_boss_cards(context, click, _STATE)
        print(f"[SpiralRest] Activated stored boss cards: {activated}", flush=True)
        morale_status = "AVAILABLE (士气已就绪)" if _STATE.morale_acquired else "NOT available (未获得士气)"
        print(f"[SpiralRest] Morale status before boss: {morale_status}", flush=True)
        return True


def read_map_hp_details(image) -> tuple[int, list[int]]:
    """Return ``(median_hp_pct, per_ally_pcts)`` from the 6 map HP bars at y=685."""
    if image is None or len(getattr(image, "shape", ())) < 3:
        return -1, []
    h, w = image.shape[:2]
    if h <= MAP_HP_BAR_Y or w < MAP_HP_BAR_SEGMENTS[-1][1]:
        return -1, []
    row = image[MAP_HP_BAR_Y]
    pcts: list[int] = []
    for x0, x1 in MAP_HP_BAR_SEGMENTS:
        seg = row[x0:x1]
        bright = (seg.max(axis=1) > 120).mean()
        pcts.append(int(round(float(bright) * 100)))
    ordered = sorted(pcts)
    return ordered[len(ordered) // 2], pcts


@AgentServer.custom_action("SpiralMapCheckHPAction")
class SpiralMapCheckHPAction(CustomAction):
    """After a battle returns to the map (能量 visible), briefly pause map auto
    so the 6 portrait HP bars appear, check HP, and either exit or resume NORMAL.
    """

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        if not _STATE.hp_check_pending:
            print("[SpiralHP] Post-battle check skipped (hp_check_pending=False)", flush=True)
            return True

        # Check the top-left energy counter first so we never pause map auto above 0/100.
        if not _STATE.energy_empty:
            probe_img = context.tasker.controller.post_screencap().wait().get()
            energy_text = _run_ocr_text(context, probe_img, (175, 25, 155, 50))
            compact = "".join(energy_text.split())
            print(f"[SpiralHP] Energy check: '{energy_text}' (policy={_STATE.config.exit_policy})", flush=True)
            if compact.startswith("0/") or compact == "0":
                _STATE.record_energy_empty()
                if _STATE.config.exit_policy == "on_empty":
                    print("[SpiralHP] Energy empty (0/100) & policy=on_empty -> routing to SpiralExitRun", flush=True)
                    context.override_next(argv.node_name, ["SpiralExitRun"])
                    return True
            else:
                _STATE.hp_check_pending = False
                return True

        if not _STATE.config.exit_policy.startswith("hp_"):
            _STATE.hp_check_pending = False
            return True

        click = _make_click(context)
        # Pause map auto so the bottom portrait HP bars are visible and unobstructed.
        print("[SpiralHP] Energy empty — pausing map auto to inspect HP bars...", flush=True)
        click(*CLICK_POINTS["map_auto_toggle"])
        hp_pct, ally_pcts = -1, []
        for attempt in range(3):
            time.sleep(1.0 if attempt == 0 else 0.7)
            img = context.tasker.controller.post_screencap().wait().get()
            hp_pct, ally_pcts = read_map_hp_details(img)
            if hp_pct > 0:
                break
            print(
                f"[SpiralHP] Attempt {attempt + 1} read HP={hp_pct}% allies={ally_pcts} "
                "(likely transition frame) — retrying...",
                flush=True,
            )
        if hp_pct <= 0:
            print(
                f"[SpiralHP] Still read HP={hp_pct}% after retries (ignoring transition frame) "
                "-> resuming AUTO NORMAL",
                flush=True,
            )
            click(*CLICK_POINTS["map_auto_normal"])
            time.sleep(0.3)
            return True
        _STATE.hp_check_pending = False
        print(
            f"[SpiralHP] Post-battle map HP={hp_pct}% allies={ally_pcts} "
            f"policy={_STATE.config.exit_policy} energy_empty={_STATE.energy_empty}",
            flush=True,
        )
        _STATE.check_hp_exit(hp_pct)
        if _STATE.should_exit_run():
            print(
                f"[SpiralHP] EXIT TRIGGERED ({hp_pct}% <= threshold) -> "
                "leaving AUTO OFF & routing to SpiralExitRun",
                flush=True,
            )
            context.override_next(argv.node_name, ["SpiralExitRun"])
            return True
        print(f"[SpiralHP] HP OK ({hp_pct}%) -> resuming AUTO NORMAL", flush=True)
        click(*CLICK_POINTS["map_auto_toggle"])
        time.sleep(0.4)
        click(*CLICK_POINTS["map_auto_normal"])
        time.sleep(0.3)
        return True


@AgentServer.custom_action("SpiralMapAutoOffAction")
class SpiralMapAutoOffAction(CustomAction):
    """Check map HP bars when AUTO OFF appears; exit if at/below threshold, else resume."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        img = context.tasker.controller.post_screencap().wait().get()
        hp_pct, ally_pcts = read_map_hp_details(img)
        print(
            f"[SpiralHP] AUTO_OFF map HP={hp_pct}% allies={ally_pcts} "
            f"policy={_STATE.config.exit_policy}",
            flush=True,
        )
        if 0 <= hp_pct <= 100:
            _STATE.check_hp_exit(hp_pct)
            if _STATE.should_exit_run():
                print(
                    f"[SpiralHP] EXIT TRIGGERED ({hp_pct}% <= threshold) -> "
                    "routing to SpiralExitRun",
                    flush=True,
                )
                context.override_next(argv.node_name, ["SpiralExitRun"])
                return True
        click = _make_click(context)
        click(*CLICK_POINTS["map_auto_toggle"])
        time.sleep(0.4)
        click(*CLICK_POINTS["map_auto_normal"])
        time.sleep(0.4)
        return True


@AgentServer.custom_action("SpiralBattleAction")
class SpiralBattleAction(CustomAction):
    """Execute scripted turns if configured, otherwise hand off to AUTO-FULL."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        params = _parse_params(argv)
        preset_name = params.get("preset") or _STATE.current_preset_name()
        preset = load_preset(preset_name)
        click = _make_click(context)
        party_order = [1, 2, 3, 4, 5, 6]

        for turn in preset.turns:
            execute_turn(turn=turn, party_order=party_order, click=click, sleep_fn=time.sleep)
            time.sleep(1.5)

        if preset.fallback == "auto_full":
            context.override_next(argv.node_name, ["[JumpBack]Auto", "SpiralWaitBattleEnd"])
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
        _STATE.record_battle_finished()
        if _STATE.should_exit_run():
            context.override_next(argv.node_name, ["SpiralExitRun"])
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
        return True


@AgentServer.custom_action("SpiralCardAction")
class SpiralCardAction(CustomAction):
    """Card-selection hook using live CN OCR keyword rules."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        click = _make_click(context)
        params = _parse_params(argv)
        card_config = load_card_config(params.get("card_config", "cards_default"))

        raw_offered = params.get("offered")
        if raw_offered is None:
            img = context.tasker.controller.post_screencap().wait().get()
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
