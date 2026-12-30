"""1280x720 coordinates and ROIs for Visionary Spiral (all touch-based).

All values are verified against live CN 1280x720 captures from MuMu Player.
"""

from typing import Dict, List, Tuple

Point = Tuple[int, int]
ROI = Tuple[int, int, int, int]  # (x, y, w, h) — MaaFramework format

# In-battle ally slots (left to right, 1-indexed in presets) — verified on CN 1280x720
ALLY_POSITIONS: Dict[int, Point] = {
    1: (120, 610),
    2: (306, 610),
    3: (492, 610),
    4: (680, 610),
    5: (846, 610),
    6: (1012, 610),
}

# In-battle enemy target positions (3-enemy layout) — verified on CN 1280x720
ENEMY_POSITIONS: Dict[str, Point] = {
    "left": (680, 355),
    "center": (880, 355),
    "right": (1090, 355),
}

# Skill button positions (top to bottom) — verified on CN 1280x720
SKILL_POSITIONS: Dict[int, Point] = {
    0: (172, 468),  # normal attack (通常攻击)
    1: (750, 195),
    2: (720, 325),
    3: (690, 455),
}

# Skill brightness check ROIs (x, y, w, h) — verified on CN 1280x720
SKILL_CHECK_ROIS: Dict[int, ROI] = {
    1: (500, 145, 620, 95),
    2: (470, 275, 620, 95),
    3: (440, 405, 620, 95),
}

# Key UI touch targets (1280x720) — verified on CN 1280x720
CLICK_POINTS: Dict[str, Point] = {
    "start_action": (1192, 608),
    "battle_empty": (40, 150),
    "spiral_empty": (460, 165),
    "auto_toggle": (245, 42),
    "auto_normal": (390, 42),
    "auto_full": (510, 42),
    "od_button": (1188, 72),
    "persona_swap": (625, 58),
    "held_cards_btn": (125, 102),
    "card_screen_held_btn": (106, 74),
    "discard_cards_btn": (1170, 74),
    "held_cards_close_btn": (1148, 86),
    "activate_card_btn": (915, 470),
    "bag_activate_btn": (925, 495),
    "store_card_btn": (365, 470),
    "map_auto_toggle": (462, 56),
    "map_auto_normal": (595, 56),
    "map_auto_full": (712, 56),
    "floor_stop_auto": (490, 500),
}

# 3-choice card screen touch targets — verified on CN 1280x720
CARD_CHOICE_POINTS: List[Point] = [
    (260, 360),
    (640, 360),
    (1020, 360),
]

CARD_REFRESH_POINTS: List[Point] = [
    (384, 152),
    (764, 152),
    (1144, 152),
]

# Held card replacement positions (4 active slots) — verified on CN 1280x720
EXISTING_CARD_POINTS: List[Point] = [
    (215, 405),
    (498, 405),
    (782, 405),
    (1065, 405),
]

DISCARD_EXISTING_CARD_POINTS: List[Point] = [
    (215, 212),
    (498, 212),
    (782, 212),
    (1065, 212),
]

# Rest stop choice points (top to bottom; index 0 = 能量回复+5) — verified on CN 1280x720
REST_OPTION_POINTS: List[Point] = [
    (720, 260),
    (720, 415),
    (720, 565),
]

# Fork choice points (top to bottom) — verified on CN 1280x720 (岔路)
FORK_OPTION_POINTS: List[Point] = [
    (720, 275),
    (720, 460),
    (720, 585),
]

# OD level button positions when the OD selector modal is open — verified on CN 1280x720
OD_LEVEL_POINTS: Dict[int, Point] = {
    1: (300, 385),
    2: (640, 385),
    3: (980, 385),
}
OD_CANCEL_POINT: Point = (640, 625)

# Held-cards overview ROIs for counting empty slots (x, y, w, h)
ACTIVE_CARD_SLOT_ROIS: List[ROI] = [
    (200, 275, 225, 58),
    (425, 275, 220, 58),
    (645, 275, 230, 58),
    (875, 275, 220, 58),
]

STORAGE_CARD_SLOT_ROIS: List[ROI] = [
    (200, 566, 225, 58),
    (425, 566, 220, 58),
    (645, 566, 230, 58),
    (875, 566, 220, 58),
]

# Split card text recognition ROIs (x, y, w, h) — verified on CN 1280x720.
# Skips the circular center icon (y ~ 235..405) and star row (y ~ 510+) so OCR
# does not merge icon art into the card title/effect text.
CARD_OPTION_TITLE_ROIS: List[ROI] = [
    (135, 160, 225, 78),
    (515, 160, 225, 78),
    (895, 160, 225, 78),
]

CARD_OPTION_DESC_ROIS: List[ROI] = [
    (135, 405, 250, 105),
    (515, 405, 250, 105),
    (895, 405, 250, 105),
]

# 附加效果卡牌列表 (held cards modal) — verified on CN 1280x720
BAG_SCROLL_SWIPE: Tuple[int, int, int, int, int] = (640, 560, 640, 160, 500)

BAG_STORAGE_CARD_POINTS: List[Point] = [
    (302, 460),
    (528, 460),
    (754, 460),
    (980, 460),
]

BAG_ACTIVE_TITLE_ROIS: List[ROI] = [
    (205 + i * 226, 215, 195, 75) for i in range(4)
]

BAG_ACTIVE_DESC_ROIS: List[ROI] = [
    (205 + i * 226, 405, 195, 90) for i in range(4)
]

BAG_STORAGE_TITLE_ROIS: List[ROI] = [
    (205 + i * 226, 315, 195, 75) for i in range(4)
]

BAG_STORAGE_DESC_ROIS: List[ROI] = [
    (205 + i * 226, 505, 195, 90) for i in range(4)
]

# Replacement modal ("已有4张附加效果卡正在发动。请选择要弃置的卡片") — verified on CN 1280x720
REPLACE_HEADER_ROI: ROI = (300, 120, 680, 60)

REPLACE_CARD_TITLE_ROIS: List[ROI] = [
    (95, 220, 235, 80),
    (380, 220, 235, 80),
    (665, 220, 235, 80),
    (950, 220, 235, 80),
]

REPLACE_CARD_DESC_ROIS: List[ROI] = [
    (95, 445, 235, 110),
    (380, 445, 235, 110),
    (665, 445, 235, 110),
    (950, 445, 235, 110),
]

# Map screen ally HP bars (y=685, 6 portrait slots) — verified on CN 1280x720
MAP_HP_BAR_Y: int = 685
MAP_HP_BAR_SEGMENTS: List[Tuple[int, int]] = [
    (185, 317),
    (331, 462),
    (475, 606),
    (620, 751),
    (764, 895),
    (908, 1040),
]

# Full card text recognition ROIs (legacy fallback, x, y, w, h)
CARD_OPTION_ROIS: List[ROI] = [
    (115, 170, 290, 380),
    (495, 170, 290, 380),
    (875, 170, 290, 380),
]
