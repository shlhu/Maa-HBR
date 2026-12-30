"""OCR keyword matcher that maps CN Spiral card text to CardRef priorities."""

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .card_priority import CardRef

PRESETS_DIR = Path(__file__).parent / "presets"


@dataclass(frozen=True)
class CardRule:
    name: str
    keywords: List[str]
    pool: int
    rank: int
    single_use: bool = False


@dataclass(frozen=True)
class CardConfig:
    non_repeatable_pools: List[int]
    rules: List[CardRule]


def parse_card_config(data: Dict[str, Any]) -> CardConfig:
    rules = [
        CardRule(
            name=str(r.get("name", "")),
            keywords=[str(k) for k in r.get("keywords", [])],
            pool=int(r["pool"]),
            rank=int(r["rank"]),
            single_use=bool(r.get("single_use", False)),
        )
        for r in data.get("rules", [])
    ]
    return CardConfig(
        non_repeatable_pools=[int(p) for p in data.get("non_repeatable_pools", [])],
        rules=rules,
    )


def load_card_config(name_or_path: str = "cards_default") -> CardConfig:
    path = Path(name_or_path)
    if not path.exists():
        path = PRESETS_DIR / f"{name_or_path}.json"
    with path.open("r", encoding="utf-8") as f:
        return parse_card_config(json.load(f))


def match_card_text(text: str, config: CardConfig) -> Optional[CardRef]:
    """Return the highest-priority matching CardRef for OCR text from a card."""
    normalized = "".join(text.split())
    if not normalized:
        return None
    is_single_use = "仅1次" in normalized or "仅一次" in normalized

    matches: List[CardRef] = []
    for rule in config.rules:
        if rule.keywords and all(kw.replace(" ", "") in normalized for kw in rule.keywords):
            matches.append(
                CardRef(
                    pool=rule.pool,
                    rank=rule.rank,
                    single_use=rule.single_use or is_single_use,
                )
            )
    if not matches:
        return None
    return min(matches, key=lambda c: c.base_score())


def match_offered_cards(
    texts: Sequence[str],
    config: CardConfig,
) -> List[Optional[CardRef]]:
    return [match_card_text(t, config) for t in texts]
