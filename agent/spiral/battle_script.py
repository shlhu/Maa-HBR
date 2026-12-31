"""Readable JSON battle-script schema and touch-only ADB executor.

Example preset JSON:
{
    "name": "boss_1",
    "fallback": "auto_full",
    "turns": [
        {
            "od_before": null,
            "actions": [
                { "slot": 1, "unit": 2, "skill": 3 },
                { "slot": 2, "unit": 6, "skill": 1, "target": "center" },
                { "slot": 3, "unit": 1, "skill": 0 }
            ],
            "od_after": 2
        }
    ]
}
"""

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from .coords import (
    ALLY_POSITIONS,
    CLICK_POINTS,
    ENEMY_POSITIONS,
    OD_LEVEL_POINTS,
    SKILL_POSITIONS,
)

TargetSpec = Union[None, str, int]

PRESETS_DIR = Path(__file__).parent / "presets"


@dataclass
class SlotAction:
    slot: int  # 1..3 front-line slot
    unit: Optional[int] = None  # initial party index 1..6 to swap into slot
    skill: int = 0  # 0 = normal attack, 1..3 = visible skill slots
    target: TargetSpec = None  # "left"/"center"/"right" or ally index 1..6
    persona_swap: bool = False


@dataclass
class TurnSpec:
    actions: List[SlotAction] = field(default_factory=list)
    od_before: Optional[int] = None  # 1, 2, or 3
    od_after: Optional[int] = None  # 1, 2, or 3
    switch_team: bool = False


@dataclass
class BattlePreset:
    name: str
    fallback: str = "auto_full"  # "auto_full", "auto_normal", "stop"
    turns: List[TurnSpec] = field(default_factory=list)


def parse_preset(data: Dict[str, Any]) -> BattlePreset:
    turns: List[TurnSpec] = []
    for raw_turn in data.get("turns", []):
        actions = [
            SlotAction(
                slot=int(a["slot"]),
                unit=int(a["unit"]) if a.get("unit") is not None else None,
                skill=int(a.get("skill", 0)),
                target=a.get("target"),
                persona_swap=bool(a.get("persona_swap", False)),
            )
            for a in raw_turn.get("actions", [])
        ]
        turns.append(
            TurnSpec(
                actions=actions,
                od_before=int(raw_turn["od_before"]) if raw_turn.get("od_before") else None,
                od_after=int(raw_turn["od_after"]) if raw_turn.get("od_after") else None,
                switch_team=bool(raw_turn.get("switch_team", False)),
            )
        )
    return BattlePreset(
        name=str(data.get("name", "unnamed")),
        fallback=str(data.get("fallback", "auto_full")),
        turns=turns,
    )


def load_preset(name_or_path: str) -> BattlePreset:
    path = Path(name_or_path)
    if not path.exists():
        path = PRESETS_DIR / f"{name_or_path}.json"
    with path.open("r", encoding="utf-8") as f:
        return parse_preset(json.load(f))


def resolve_target_point(
    target: TargetSpec,
    party_order: List[int],
) -> Optional[tuple[int, int]]:
    if target is None:
        return None
    if isinstance(target, str):
        return ENEMY_POSITIONS.get(target)
    if 1 <= target <= 6:
        current_slot = party_order.index(target) + 1
        return ALLY_POSITIONS[current_slot]
    return None


def _portraits_swapped(before, after, slot_a: int, slot_b: int) -> bool:
    """Threshold-free inner-face cross-match verifying slot_a and slot_b swapped."""
    def _crop(img, slot: int):
        cx, _ = ALLY_POSITIONS[slot]
        return img[588:632, cx - 24 : cx + 24].astype("float32")

    def _mad(p, q) -> float:
        diff = p - q
        if hasattr(diff, "mean"):
            return float(abs(diff).mean())
        return 0.0

    if before is None or after is None:
        return True
    a0, b0 = _crop(before, slot_a), _crop(before, slot_b)
    a1, b1 = _crop(after, slot_a), _crop(after, slot_b)
    return (_mad(a1, b0) + _mad(b1, a0)) < (_mad(a1, a0) + _mad(b1, b0))


def execute_turn(
    turn: TurnSpec,
    party_order: List[int],
    click: Callable[[int, int], None],
    sleep_fn: Callable[[float], None],
    tap_delay: float = 0.25,
    wait_ready: Optional[Callable[[float], Union[bool, str]]] = None,
    snap_fn: Optional[Callable[[], Any]] = None,
    is_od_menu_open: Optional[Callable[[], bool]] = None,
) -> str:
    """Execute one scripted turn purely via touch clicks.

    ``party_order`` is mutated in place to track swaps (initial unit ids 1..6).
    If ``is_od_menu_open`` is provided, ``od_before`` confirms the OD popup
    actually opened (``取消`` visible) before clicking the OD level button and
    confirms it closed afterward. If ``wait_ready`` is provided, it is called
    after ``od_before`` and ``persona_swap`` to wait for the live command bar
    to leave and return. If ``snap_fn`` is provided, each front/back swap is
    verified with an inner-face cross-match before mutating ``party_order``.
    Returns ``"ok"``, ``"od_failed"``, ``"swap_failed"``, or the non-ready
    status (``"ended"``, ``"wiped"``, ``"timeout"``).
    """
    if turn.od_before in OD_LEVEL_POINTS:
        if is_od_menu_open is not None:
            opened = False
            for _ in range(2):
                click(*CLICK_POINTS["od_button"])
                deadline_open = 2.0
                elapsed = 0.0
                while elapsed < deadline_open:
                    sleep_fn(0.25)
                    elapsed += 0.25
                    if is_od_menu_open():
                        opened = True
                        break
                if opened:
                    break
            if not opened:
                return "od_failed"
            click(*OD_LEVEL_POINTS[turn.od_before])
            if wait_ready is not None:
                res = wait_ready(15.0)
                if res is False:
                    return "timeout"
                if isinstance(res, str) and res != "ready":
                    return res
            else:
                sleep_fn(4.0)
            if is_od_menu_open():
                return "od_failed"
        else:
            click(*CLICK_POINTS["od_button"])
            sleep_fn(0.8)
            click(*OD_LEVEL_POINTS[turn.od_before])
            if wait_ready is not None:
                res = wait_ready(15.0)
                if res is False:
                    return "timeout"
                if isinstance(res, str) and res != "ready":
                    return res
            else:
                sleep_fn(4.0)

    # Perform all front-line swaps before selecting skills so back-row skills
    # never misfire.
    for action in turn.actions:
        if action.unit is None:
            continue
        current_slot = party_order.index(action.unit) + 1
        if current_slot != action.slot:
            before = snap_fn() if snap_fn is not None else None
            click(*CLICK_POINTS["battle_empty"])
            sleep_fn(tap_delay)
            click(*ALLY_POSITIONS[current_slot])
            sleep_fn(tap_delay)
            click(*ALLY_POSITIONS[action.slot])
            if snap_fn is not None:
                swapped = False
                for wait_s in (0.3, 0.3, 0.3, 0.3):
                    sleep_fn(wait_s)
                    if _portraits_swapped(before, snap_fn(), current_slot, action.slot):
                        swapped = True
                        break
                if not swapped:
                    return "swap_failed"
            else:
                sleep_fn(tap_delay)
            party_order[action.slot - 1], party_order[current_slot - 1] = (
                party_order[current_slot - 1],
                party_order[action.slot - 1],
            )

    for action in turn.actions:
        if action.persona_swap:
            click(*CLICK_POINTS["battle_empty"])
            sleep_fn(tap_delay)
            click(*ALLY_POSITIONS[action.slot])
            sleep_fn(tap_delay)
            click(*CLICK_POINTS["persona_swap"])
            if wait_ready is not None:
                res = wait_ready(15.0)
                if res is False:
                    return "timeout"
                if isinstance(res, str) and res != "ready":
                    return res
            else:
                sleep_fn(2.0)

    for action in turn.actions:
        click(*CLICK_POINTS["battle_empty"])
        sleep_fn(tap_delay)
        click(*ALLY_POSITIONS[action.slot])
        sleep_fn(0.35)
        skill_pt = SKILL_POSITIONS.get(action.skill, SKILL_POSITIONS[0])
        click(*skill_pt)
        sleep_fn(0.45 if isinstance(action.target, int) else tap_delay)
        target_pt = resolve_target_point(action.target, party_order)
        if target_pt is not None:
            click(*target_pt)
            sleep_fn(tap_delay)

    click(*CLICK_POINTS["start_action"])
    sleep_fn(0.3)

    if turn.od_after in OD_LEVEL_POINTS:
        sleep_fn(0.8)
        click(*CLICK_POINTS["od_button"])
        sleep_fn(0.5)
        click(*OD_LEVEL_POINTS[turn.od_after])
        sleep_fn(1.0)
    return "ok"
