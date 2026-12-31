import sys
from pathlib import Path
import unittest

# Allow importing `spiral` without modifying PYTHONPATH.
AGENT_DIR = Path(__file__).resolve().parent.parent / "agent"
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from spiral.battle_script import execute_turn, load_preset, parse_preset
from spiral.card_matcher import load_card_config, match_card_text, match_offered_cards
from spiral.card_priority import (
    CardRef,
    EMPTY_SLOT_SCORE,
    LOCKED_CARD,
    NON_REPEATABLE_PENALTY,
    decide_card_action,
    score_cards,
)
from spiral.state import SpiralConfig, SpiralState


class TestCardPriority(unittest.TestCase):
    def test_repeatable_scores(self):
        active = [CardRef(0, 1), None]
        offered = [CardRef(0, 0), CardRef(2, 5)]
        a_scores, o_scores = score_cards(active, offered)
        self.assertEqual(a_scores, [1, EMPTY_SLOT_SCORE])
        self.assertEqual(o_scores, [0, 205])

    def test_non_repeatable_penalizes_worse_duplicates(self):
        active = [CardRef(0, 1), CardRef(0, 3), LOCKED_CARD, None]
        offered = [CardRef(0, 2), CardRef(0, 0)]
        a_scores, o_scores = score_cards(active, offered, non_repeatable_pools=[0])
        # Best global is offered[1] (0, 0); best active is active[0] (0, 1)
        self.assertEqual(a_scores[0], 1)
        self.assertEqual(a_scores[1], 3 + NON_REPEATABLE_PENALTY)
        self.assertEqual(a_scores[2], -101)
        self.assertEqual(a_scores[3], EMPTY_SLOT_SCORE)
        self.assertEqual(o_scores[0], 2 + NON_REPEATABLE_PENALTY)
        self.assertEqual(o_scores[1], 0)

    def test_round1_defers_pool3_and_round2_picks_it(self):
        active = [None, None, None, None]
        storage = [None, None, None, None]
        offered = [CardRef(3, 0), CardRef(4, 0), CardRef(5, 0)]

        d1 = decide_card_action(active, storage, offered, search_round=1, store_on_round1=False)
        self.assertEqual(d1.action, "refresh")

        d2 = decide_card_action(active, storage, offered, search_round=2)
        self.assertEqual(d2.action, "activate")
        self.assertEqual(d2.offered_index, 0)

    def test_storage_before_immediate_after_refresh(self):
        active = [LOCKED_CARD] * 4
        storage = [None, None, None, None]
        offered = [CardRef(4, 0), CardRef(5, 0), None]

        d = decide_card_action(active, storage, offered, search_round=2)
        self.assertEqual(d.action, "store")
        self.assertEqual(d.offered_index, 1)

    def test_immediate_when_storage_full(self):
        active = [LOCKED_CARD] * 4
        storage = [LOCKED_CARD] * 4
        offered = [CardRef(4, 0), CardRef(5, 0), None]

        d = decide_card_action(active, storage, offered, search_round=2)
        self.assertEqual(d.action, "immediate")
        self.assertEqual(d.offered_index, 0)

    def test_replace_worse_active_card(self):
        active = [CardRef(0, 0), CardRef(2, 5), CardRef(1, 0), LOCKED_CARD]
        storage = [None] * 4
        offered = [CardRef(1, 2), CardRef(0, 1), None]

        d = decide_card_action(active, storage, offered, search_round=1)
        self.assertEqual(d.action, "replace")
        self.assertEqual(d.offered_index, 1)
        self.assertEqual(d.replace_index, 1)


class TestSpiralState(unittest.TestCase):
    def test_hp_20_triggers_immediate_exit(self):
        state = SpiralState(config=SpiralConfig(exit_policy="hp_20"))
        state.check_hp_exit(50)
        self.assertFalse(state.should_exit_run())
        state.check_hp_exit(24)
        self.assertTrue(state.should_exit_run())

    def test_sync_prunes_expired_single_use(self):
        state = SpiralState()
        state.active_cards = [
            CardRef(0, 0, single_use=True),
            CardRef(1, 0, single_use=False),
            None,
            None,
        ]
        state.sync_card_counts(active_count=1, storage_count=2)
        self.assertEqual(state.active_cards[0], CardRef(1, 0, single_use=False))
        self.assertIsNone(state.active_cards[1])
        self.assertEqual(state.storage_cards[0], LOCKED_CARD)
        self.assertEqual(state.storage_cards[1], LOCKED_CARD)
        self.assertIsNone(state.storage_cards[2])

    def test_exit_after_5_empty_battles(self):
        state = SpiralState(config=SpiralConfig(exit_policy="after_5_empty"))
        state.record_energy_empty()
        for _ in range(4):
            state.record_battle_finished()
            self.assertFalse(state.should_exit_run())
        state.record_battle_finished()
        self.assertTrue(state.should_exit_run())

    def test_on_empty_exits_after_next_mob(self):
        state = SpiralState(config=SpiralConfig(exit_policy="on_empty"))
        state.record_energy_empty()
        self.assertFalse(state.should_exit_run())
        state.record_battle_finished()
        self.assertTrue(state.should_exit_run())

    def test_boss_fight_does_not_increment_post_empty_counter(self):
        state = SpiralState(config=SpiralConfig(exit_policy="after_5_empty"))
        state.record_energy_empty()
        state.next_battle_is_boss = True
        state.record_battle_finished()
        self.assertEqual(state.boss_count, 2)
        self.assertEqual(state.post_empty_battles, 0)

    def test_rest_stop_condition(self):
        state = SpiralState(config=SpiralConfig(stop_policy="no_pool0_boss_2"))
        state.boss_count = 1
        self.assertFalse(state.should_stop_at_rest())
        state.boss_count = 2
        self.assertTrue(state.should_stop_at_rest())
        state.active_cards[0] = CardRef(0, 0)
        self.assertFalse(state.should_stop_at_rest())


class TestBattleScript(unittest.TestCase):
    def test_load_default_presets(self):
        mob = load_preset("mob_default")
        boss = load_preset("boss_default")
        self.assertEqual(mob.fallback, "auto_full")
        self.assertEqual(boss.fallback, "stop")

    def test_execute_turn_swaps_and_clicks(self):
        preset = parse_preset(
            {
                "name": "test_boss",
                "fallback": "auto_full",
                "turns": [
                    {
                        "od_before": 1,
                        "actions": [
                            {"slot": 1, "unit": 4, "skill": 2, "target": "center"},
                            {"slot": 2, "unit": 2, "skill": 0},
                        ],
                        "od_after": 2,
                    }
                ],
            }
        )
        clicks = []
        party = [1, 2, 3, 4, 5, 6]
        execute_turn(
            preset.turns[0],
            party_order=party,
            click=lambda x, y: clicks.append((x, y)),
            sleep_fn=lambda _: None,
        )
        self.assertEqual(party, [4, 2, 3, 1, 5, 6])
        self.assertGreater(len(clicks), 6)


class TestCardMatcher(unittest.TestCase):
    def test_matches_live_cn_card_texts(self):
        cfg = load_card_config("cards_default")
        offered = match_offered_cards(
            [
                "SP+20 下场战斗开始时 SP+20(仅1次)",
                "根据信念数量提升技能攻击力(最大500%)",
                "连击数提升 连击数(特大伤害)持续提升1次[单独发动]",
            ],
            cfg,
        )
        # SP+20 and Pool 3 filler cards are removed and treated as skips.
        self.assertIsNone(offered[0])
        self.assertIsNone(offered[1])
        self.assertEqual(offered[2], CardRef(5, 1, single_use=False))

        # Round 1 keeps the best Pool 5 boss card (index 2) and rerolls the other two slots.
        d1 = decide_card_action([None] * 4, [None] * 4, offered, search_round=1)
        self.assertEqual(d1.action, "refresh")
        self.assertEqual(d1.refresh_indices, (0, 1))

        # If storage is full, round 1 rerolls all 3 slots; round 2 discards if still no Pool 0/4.
        d1_full = decide_card_action([None] * 4, [LOCKED_CARD] * 4, offered, search_round=1)
        self.assertEqual(d1_full.action, "refresh")
        self.assertEqual(d1_full.refresh_indices, (0, 1, 2))

        d2 = decide_card_action([None] * 4, [LOCKED_CARD] * 4, offered, search_round=2)
        self.assertEqual(d2.action, "discard")

    def test_matches_crystal_morale_and_boss_rules(self):
        cfg = load_card_config("cards_default")
        offered = match_offered_cards(
            [
                "全部有色结晶掉落率提升 全部有色结晶掉落率小幅提升【不可重复】",
                "士气等级最大 下次战斗开始时赋予全体友方士气等级+10(最大10)",
                "敌方雷属性抗性下降 100%",
                "有色结晶(黄)掉落率提升 大幅提升",
                "体力因子掉落率提升【雷】",
                "士气等级10及以上时 技能升攻和降防效果量+50%",
            ],
            cfg,
        )
        self.assertEqual(offered[0], CardRef(0, 1, single_use=False))
        self.assertEqual(offered[1], CardRef(0, 0, single_use=True))
        self.assertEqual(offered[2], CardRef(5, 11, single_use=False))
        self.assertEqual(offered[3], CardRef(0, 3, single_use=False))
        # Stat factor drop cards must be ignored.
        self.assertIsNone(offered[4])
        # Conditional buff mentioning 士气等级10 must NOT false-match Morale max.
        self.assertIsNone(offered[5])

    def test_single_use_freed_on_battle_finished(self):
        state = SpiralState()
        state.active_cards = [
            CardRef(0, 1, single_use=False),
            CardRef(0, 0, single_use=True),
            None,
            None,
        ]
        state.record_battle_finished()
        self.assertEqual(
            state.active_cards,
            [CardRef(0, 1, single_use=False), None, None, None],
        )

    def test_unknown_card_returns_none(self):
        cfg = load_card_config("cards_default")
        self.assertIsNone(match_card_text("完全未知的新卡片", cfg))


class TestSpiralPipelineInvariants(unittest.TestCase):
    def test_in_battle_latch_is_idempotent(self):
        state = SpiralState()
        state.in_battle = True
        self.assertTrue(state.finish_battle_if_pending())
        self.assertFalse(state.in_battle)
        self.assertTrue(state.hp_check_pending)
        self.assertEqual(state.mob_battle_count, 1)
        # Calling again without re-entering battle must be a no-op.
        self.assertFalse(state.finish_battle_if_pending())
        self.assertEqual(state.mob_battle_count, 1)

    def test_spiral_json_graph_invariants(self):
        import json

        spiral_path = Path(__file__).resolve().parent.parent / "assets" / "resource" / "pipeline" / "Spiral.json"
        data = json.loads(spiral_path.read_text(encoding="utf-8"))
        # External nodes reused from upstream Maa-HBR pipelines.
        upstream = {
            "SelectStageType",
            "SelectDungeonType",
            "StartFight",
            "HasSelectedUnit",
            "UnitList",
            "OK",
            "Auto",
            "SkipStory",
            "GiveUp",
        }
        for node_name, node in data.items():
            for ref in node.get("next", []):
                clean = ref.replace("[JumpBack]", "")
                self.assertTrue(
                    clean in data or clean in upstream,
                    f"Dangling ref '{clean}' in {node_name}.next",
                )

        recovery = {
            "[JumpBack]SpiralRecoverBiliLogin",
            "[JumpBack]SpiralRecoverTitle",
            "[JumpBack]SpiralRecoverLauncher",
        }
        for loop_node in ("SpiralLoop", "SpiralWaitBattleEnd", "SpiralExitRun", "SpiralWaitRetreatMenu"):
            nxt = set(data[loop_node]["next"])
            self.assertTrue(recovery.issubset(nxt), f"{loop_node} missing recovery nodes: {recovery - nxt}")

        self.assertNotIn("[JumpBack]SpiralTapEmpty", data["SpiralLoop"]["next"])
        self.assertNotIn("SpiralTapEmpty", data["SpiralLoop"]["next"])
        self.assertIn("SpiralBattleEnd", data["SpiralLoop"]["next"])
        self.assertNotIn("[JumpBack]SpiralBattleEnd", data["SpiralLoop"]["next"])
        self.assertNotIn("pre_wait_freezes", data["SpiralMapCheckHP"])
        exit_next = data["SpiralExitRun"]["next"]
        self.assertLess(exit_next.index("SpiralCollapseAutoBar"), exit_next.index("SpiralOpenRetreatMenu"))
        self.assertLess(exit_next.index("SpiralPauseForExit"), exit_next.index("SpiralOpenRetreatMenu"))
        self.assertIn("SpiralBattleEnd", data["SpiralWaitBattleEnd"]["next"])
        self.assertIn("SpiralRunEnded", data["SpiralWaitBattleEnd"]["next"])
        self.assertIn("SpiralMapAutoOff", data["SpiralWaitBattleEnd"]["next"])


if __name__ == "__main__":
    unittest.main()
