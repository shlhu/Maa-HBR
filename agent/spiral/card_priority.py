"""Clean-room priority scoring for Visionary Spiral enchantment cards.

Cards are represented as ``CardRef(pool, rank, single_use)``:
- Lower ``pool`` number = higher priority pool.
  Pools 0..2 are selectable on round 1; pool 3 is selectable on round 2 (after
  refreshing once); pool 4 is immediate-use; pool 5 is storage.
- Lower ``rank`` number within a pool = higher priority card.
- ``LOCKED_CARD`` (pool=-1, rank=-1) marks an already-equipped card whose identity
  was not tracked before the run started, so it is never replaced.
- ``None`` represents an empty active slot.
"""

from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

POOL_STRIDE = 100
NON_REPEATABLE_PENALTY = POOL_STRIDE * POOL_STRIDE
EMPTY_SLOT_SCORE = NON_REPEATABLE_PENALTY
IMMEDIATE_POOL = 4
STORAGE_POOL = 5
ROUND_2_ONLY_POOL = 3


@dataclass(frozen=True)
class CardRef:
    pool: int
    rank: int
    single_use: bool = False

    def base_score(self) -> int:
        return self.pool * POOL_STRIDE + self.rank


LOCKED_CARD = CardRef(pool=-1, rank=-1, single_use=False)


def score_cards(
    active: Sequence[Optional[CardRef]],
    offered: Sequence[Optional[CardRef]],
    non_repeatable_pools: Iterable[int] = (),
    empty_score: int = EMPTY_SLOT_SCORE,
) -> Tuple[List[int], List[int]]:
    """Return adjusted priority scores for ``(active, offered)``.

    Lower score means higher priority. For any pool listed in
    ``non_repeatable_pools``:
    - Across ``active + offered``, only the single best (lowest base score,
      leftmost on tie) card avoids the penalty.
    - Offered duplicates that are not the global best receive
      ``+NON_REPEATABLE_PENALTY``.
    - Active duplicates only receive ``+NON_REPEATABLE_PENALTY`` when there is
      already more than one card from that pool currently active (and it is not
      the best active card).
    """
    non_rep = set(non_repeatable_pools)
    combined: List[Optional[CardRef]] = list(active) + list(offered)
    n_active = len(active)

    scores: List[int] = [
        empty_score if card is None else card.base_score()
        for card in combined
    ]

    for pool_id in non_rep:
        all_indices = [
            i for i, card in enumerate(combined)
            if card is not None and card.pool == pool_id
        ]
        if len(all_indices) <= 1:
            continue

        active_indices = [i for i in all_indices if i < n_active]
        best_global = min(all_indices, key=lambda i: combined[i].base_score())  # type: ignore[union-attr]
        best_active = (
            min(active_indices, key=lambda i: combined[i].base_score())  # type: ignore[union-attr]
            if active_indices
            else None
        )

        for i in all_indices:
            if i == best_global or scores[i] < 0:
                continue
            if i < n_active:
                if len(active_indices) > 1 and i != best_active:
                    scores[i] += NON_REPEATABLE_PENALTY
            else:
                scores[i] += NON_REPEATABLE_PENALTY

    return scores[:n_active], scores[n_active:]


@dataclass(frozen=True)
class CardDecision:
    action: str  # "activate", "replace", "store", "immediate", "refresh", "discard"
    offered_index: Optional[int] = None
    replace_index: Optional[int] = None
    refresh_indices: Optional[Tuple[int, ...]] = None
    reason: str = ""


def decide_card_action(
    active: Sequence[Optional[CardRef]],
    storage: Sequence[Optional[CardRef]],
    offered: Sequence[Optional[CardRef]],
    search_round: int,
    non_repeatable_pools: Iterable[int] = (),
    store_on_round1: bool = False,
) -> CardDecision:
    """Choose the next action on the 3-card selection screen.

    - Round 1: activate/replace cards from pools 0..2; if none match, reroll
      every slot that is not the best Pool 5 (storage) card when storage has
      space (unless ``store_on_round1`` is explicitly enabled to store without
      rerolling). If no Pool 5 card is present or storage is full, reroll all.
    - Round 2: allow pool 3 as well (if configured); if nothing fits, store
      the best pool 5 card if a slot is free, then pool 4 (immediate), else discard.
    """
    active_count = sum(1 for c in active if c is not None)
    storage_count = sum(1 for c in storage if c is not None)

    active_scores, offered_scores = score_cards(
        active=active,
        offered=offered,
        non_repeatable_pools=non_repeatable_pools,
    )

    if offered:
        best_idx = min(range(len(offered)), key=lambda i: offered_scores[i])
        best_card = offered[best_idx]
        best_score = offered_scores[best_idx]

        if best_card is not None and best_card.pool not in (IMMEDIATE_POOL, STORAGE_POOL):
            if search_round == 1 and best_card.pool == ROUND_2_ONLY_POOL:
                pass  # defer pool 3 to round 2, still check store_on_round1 below
            elif active_count < len(active):
                if best_score < EMPTY_SLOT_SCORE:
                    return CardDecision(
                        action="activate",
                        offered_index=best_idx,
                        reason=f"fill empty slot with {best_card}",
                    )
            else:
                worst_idx = max(range(len(active)), key=lambda i: active_scores[i])
                worst_score = active_scores[worst_idx]
                if best_score < worst_score:
                    return CardDecision(
                        action="replace",
                        offered_index=best_idx,
                        replace_index=worst_idx,
                        reason=f"replace active[{worst_idx}] with {best_card}",
                    )

    storage_candidates = (
        [
            (idx, card)
            for idx, card in enumerate(offered)
            if card is not None and card.pool == STORAGE_POOL
        ]
        if storage_count < len(storage)
        else []
    )
    best_storage = (
        min(storage_candidates, key=lambda pair: pair[1].base_score())
        if storage_candidates
        else None
    )

    if search_round == 1:
        if best_storage is not None:
            best_store_idx, best_store_card = best_storage
            if store_on_round1:
                return CardDecision(
                    action="store",
                    offered_index=best_store_idx,
                    reason=f"store {best_store_card} on sight",
                )
            refresh_indices = tuple(
                i for i in range(len(offered)) if i != best_store_idx
            )
            if refresh_indices:
                return CardDecision(
                    action="refresh",
                    refresh_indices=refresh_indices,
                    reason=f"keep best storage card [{best_store_idx}] and reroll others",
                )
        return CardDecision(
            action="refresh",
            refresh_indices=tuple(range(len(offered))),
            reason="no eligible card on round 1",
        )

    if best_storage is not None:
        best_store_idx, best_store_card = best_storage
        return CardDecision(
            action="store",
            offered_index=best_store_idx,
            reason=f"store {best_store_card}",
        )

    for idx, card in enumerate(offered):
        if card is not None and card.pool == IMMEDIATE_POOL:
            return CardDecision(
                action="immediate",
                offered_index=idx,
                reason=f"activate immediate {card}",
            )

    return CardDecision(action="discard", reason="no desirable card after refresh")
