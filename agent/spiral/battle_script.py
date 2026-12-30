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


def execute_turn(
    turn: TurnSpec,
    party_order: List[int],
    click: Callable[[int, int], None],
    sleep_fn: Callable[[float], None],
    tap_delay: float = 0.25,
) -> None:
    """Execute one scripted turn purely via touch clicks.

    ``party_order`` is mutated in place to track swaps (initial unit ids 1..6).
    """
    if turn.od_before in OD_LEVEL_POINTS:
        click(*CLICK_POINTS["od_button"])
        sleep_fn(0.6)
        click(*OD_LEVEL_POINTS[turn.od_before])
        sleep_fn(1.5)

    # Perform all front-line swaps before selecting skills so back-row skills
    # never misfire.
    for action in turn.actions:
        if action.unit is None:
            continue
        current_slot = party_order.index(action.unit) + 1
        if current_slot != action.slot:
            click(*CLICK_POINTS["battle_empty"])
            sleep_fn(tap_delay)
            click(*ALLY_POSITIONS[current_slot])
            sleep_fn(tap_delay)
            click(*ALLY_POSITIONS[action.slot])
            party_order[action.slot - 1], party_order[current_slot - 1] = (
                party_order[current_slot - 1],
                party_order[action.slot - 1],
            )
            sleep_fn(tap_delay)

    for action in turn.actions:
        if action.persona_swap:
            click(*CLICK_POINTS["battle_empty"])
            sleep_fn(tap_delay)
            click(*ALLY_POSITIONS[action.slot])
            sleep_fn(tap_delay)
            click(*CLICK_POINTS["persona_swap"])
            sleep_fn(2.0)

    for action in turn.actions:
        click(*CLICK_POINTS["battle_empty"])
        sleep_fn(tap_delay)
        click(*ALLY_POSITIONS[action.slot])
        sleep_fn(0.35)
        skill_pt = SKILL_POSITIONS.get(action.skill, SKILL_POSITIONS[0])
        click(*skill_pt)
        sleep_fn(tap_delay)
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
