"""Per-run state tracking and exit/stop policies for Visionary Spiral."""

from dataclasses import dataclass, field
from typing import List, Optional

from .card_priority import CardRef, LOCKED_CARD

MAX_CARD_SLOTS = 4
DEFAULT_POST_EMPTY_BATTLES = 5


@dataclass
class SpiralConfig:
    start_floor: int = 51
    rest_choice_index: int = 0  # 0 = energy +5
    fork_choice_index: int = 1  # 1 = rare-item / lower branch on 2-choice forks
    exit_policy: str = "on_empty"  # "on_empty", "hp_20", "after_5_empty", "hp_0", "hp_40", "hp_60", "hp_80"
    stop_policy: str = "none"  # "none", "boss_1", "boss_2", "boss_3", "no_pool0_boss_1", ...
    non_repeatable_pools: List[int] = field(default_factory=list)
    mob_preset: str = "mob_default"
    boss_presets: List[str] = field(default_factory=lambda: ["boss_default"])
    item_limits: dict = field(
        default_factory=lambda: {
            "dungeon_ticket": 0,
            "backup_ap": 0,
            "ap_stone": 0,
            "ap": -1,  # -1 = spend all available
        }
    )


@dataclass
class SpiralState:
    config: SpiralConfig = field(default_factory=SpiralConfig)
    floor: int = 51
    room: int = 1
    mob_battle_count: int = 0
    boss_count: int = 1
    next_battle_is_boss: bool = False
    in_battle: bool = False
    hp_check_pending: bool = False
    morale_acquired: bool = False
    energy_empty: bool = False
    exit_requested: bool = False
    post_empty_battles: int = 0
    active_cards: List[Optional[CardRef]] = field(
        default_factory=lambda: [None] * MAX_CARD_SLOTS
    )
    storage_cards: List[Optional[CardRef]] = field(
        default_factory=lambda: [None] * MAX_CARD_SLOTS
    )
    item_used: dict = field(
        default_factory=lambda: {
            "dungeon_ticket": 0,
            "backup_ap": 0,
            "ap_stone": 0,
            "ap": 0,
        }
    )

    def reset_run(self) -> None:
        self.floor = self.config.start_floor
        self.room = 1
        self.mob_battle_count = 0
        self.boss_count = 1
        self.next_battle_is_boss = False
        self.in_battle = False
        self.hp_check_pending = False
        self.morale_acquired = False
        self.energy_empty = False
        self.exit_requested = False
        self.post_empty_battles = 0
        self.active_cards = [None] * MAX_CARD_SLOTS
        self.storage_cards = [None] * MAX_CARD_SLOTS

    def sync_card_counts(self, active_count: int, storage_count: int) -> None:
        """Reconcile tracked card slots with the live UI counts."""
        tracked_active = sum(1 for c in self.active_cards if c is not None)
        if tracked_active > active_count:
            # Drop expired single-use cards first.
            remaining = [
                c for c in self.active_cards
                if c is not None and not c.single_use
            ]
            remaining.extend([None] * MAX_CARD_SLOTS)
            self.active_cards = remaining[:MAX_CARD_SLOTS]

        for i in range(MAX_CARD_SLOTS):
            if i < active_count:
                if self.active_cards[i] is None:
                    self.active_cards[i] = LOCKED_CARD
            else:
                self.active_cards[i] = None

        for i in range(MAX_CARD_SLOTS):
            if i < storage_count:
                if self.storage_cards[i] is None:
                    self.storage_cards[i] = LOCKED_CARD
            else:
                self.storage_cards[i] = None

    def has_pool0_card(self) -> bool:
        return any(c is not None and c.pool == 0 for c in self.active_cards)

    def should_stop_at_rest(self) -> bool:
        policy = self.config.stop_policy
        if policy == "none":
            return False
        if policy.startswith("boss_"):
            target = int(policy.split("_", 1)[1])
            return self.boss_count >= target
        if policy.startswith("no_pool0_boss_"):
            target = int(policy.split("_")[-1])
            return (not self.has_pool0_card()) and self.boss_count >= target
        return False

    def record_energy_empty(self) -> None:
        self.energy_empty = True
        if self.config.exit_policy == "on_empty":
            self.post_empty_battles = DEFAULT_POST_EMPTY_BATTLES - 1

    def check_hp_exit(self, hp_percent: int) -> None:
        """Flag immediate exit after the current fight if HP hits the threshold."""
        if hp_percent < 0:
            return
        thresholds = {
            "hp_0": 0,
            "hp_20": 25,  # visual 20% bar reads ~24% due to bright left/right caps
            "hp_40": 45,
            "hp_60": 65,
            "hp_80": 85,
        }
        if hp_percent == 0 or (
            self.config.exit_policy in thresholds
            and hp_percent <= thresholds[self.config.exit_policy]
        ):
            self.exit_requested = True
            self.energy_empty = True
            self.post_empty_battles = DEFAULT_POST_EMPTY_BATTLES

    def record_battle_finished(self) -> None:
        # Single-use active cards (e.g. 士气等级最大, SP+20) are consumed by the battle.
        remaining = [
            c for c in self.active_cards
            if c is not None and not c.single_use
        ]
        remaining.extend([None] * MAX_CARD_SLOTS)
        self.active_cards = remaining[:MAX_CARD_SLOTS]

        if self.next_battle_is_boss:
            self.next_battle_is_boss = False
            self.boss_count += 1
        else:
            self.mob_battle_count += 1
            if self.energy_empty:
                self.post_empty_battles += 1
        self.in_battle = False
        self.hp_check_pending = True

    def finish_battle_if_pending(self) -> bool:
        """Idempotent battle-end latch: records completion exactly once even if 奖励 is missed."""
        if not self.in_battle:
            return False
        self.record_battle_finished()
        return True

    def should_exit_run(self) -> bool:
        return self.exit_requested or (
            self.energy_empty and self.post_empty_battles >= DEFAULT_POST_EMPTY_BATTLES
        )

    def current_preset_name(self) -> str:
        if self.next_battle_is_boss:
            idx = min(self.boss_count - 1, len(self.config.boss_presets) - 1)
            return self.config.boss_presets[max(idx, 0)]
        return self.config.mob_preset
