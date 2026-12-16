"""Synthetic unit tests for short_drama_audio (pluggable voice clone + QA gates)
and short_drama_batch (fast-lane gating, budget/allowlist fuses, smart revision routing, Feishu cards).
"""
from __future__ import annotations

import unittest

from video_factory.runtime_store import RuntimeFault
from video_factory.short_drama_audio import (
    DEFAULT_MANDARIN_POLYPHONES,
    SegmentQA,
    VOICE_PROVIDER_INDEXTTS2,
    VOICE_PROVIDER_MINIMAX_26,
    build_pronunciation_dict,
    evaluate_master_qa,
    plan_voice_clone_synthesis,
)
from video_factory.short_drama_batch import (
    BatchPolicy,
    REVISION_ROUTE_TARGETED_RESHOOT,
    REVISION_ROUTE_ZERO_COST_REMUX,
    authorize_paid_dispatch,
    build_feishu_review_card,
    classify_revision_intent,
    evaluate_fast_lane_next_stage,
    extract_latest_user_feedback,
)


class ShortDramaAudioAndBatchTests(unittest.TestCase):
    def test_pronunciation_dict_includes_buji_and_deduplicates_overrides(self) -> None:
        d = build_pronunciation_dict(["补给/(bu3)(ji3)", "人参/(ren2)(shen1)"])
        tones = d["tone"]
        self.assertIn("补给/(bu3)(ji3)", tones)
        self.assertIn("人参/(ren2)(shen1)", tones)
        self.assertEqual(tones.count("补给/(bu3)(ji3)"), 1)
        self.assertEqual(len(tones), len(DEFAULT_MANDARIN_POLYPHONES) + 1)

    def test_plan_voice_clone_defaults_to_minimax_and_allows_indextts2_slot(self) -> None:
        plan = plan_voice_clone_synthesis(
            {
                "task_id": "SYN-20260101-001",
                "speaker_tag": "narrator_a",
                "lines": {"flow.mp3": "日常营养补给，温和省心。"},
            }
        )
        self.assertEqual(plan["provider"], VOICE_PROVIDER_MINIMAX_26)
        self.assertEqual(plan["paid_model_calls"], 0)
        self.assertIn("补给/(bu3)(ji3)", plan["pronunciation_dict"]["tone"])

        ext_plan = plan_voice_clone_synthesis(
            {
                "task_id": "SYN-20260101-002",
                "speaker_tag": "narrator_b",
                "provider": VOICE_PROVIDER_INDEXTTS2,
                "lines": {"flow.mp3": "测试本地化扩展位。"},
            }
        )
        self.assertEqual(ext_plan["provider"], VOICE_PROVIDER_INDEXTTS2)

        with self.assertRaisesRegex(RuntimeFault, "VOICE_PROVIDER_UNSUPPORTED"):
            plan_voice_clone_synthesis(
                {
                    "task_id": "SYN-20260101-003",
                    "speaker_tag": "narrator_c",
                    "provider": "unknown_tts",
                    "lines": {"a.mp3": "hi"},
                }
            )

    def test_evaluate_master_qa_passes_clean_and_blocks_silent_vo_or_drift(self) -> None:
        clean = evaluate_master_qa(
            [
                SegmentQA("B1", 8.0000, 8.0000, -15.2, True),
                SegmentQA("C03_04_05", 12.1250, 12.1250, -18.4, True),
                SegmentQA("CARD", 0.6667, 0.6667, -91.0, False),
            ],
            final_video_dur=20.7917,
            final_audio_dur=20.7920,
        )
        self.assertTrue(clean["passed"])
        self.assertEqual(clean["violations"], [])

        broken = evaluate_master_qa(
            [
                SegmentQA("B1", 8.0000, 8.0000, -15.2, True),
                SegmentQA("C03", 5.0000, 4.6500, -91.0, True),
            ],
            final_video_dur=13.0000,
            final_audio_dur=12.6500,
        )
        self.assertFalse(broken["passed"])
        self.assertTrue(any("SEG_AV_DRIFT:C03" in v for v in broken["violations"]))
        self.assertTrue(any("SEG_SPEECH_SILENT:C03" in v for v in broken["violations"]))
        self.assertTrue(any("FINAL_AV_DRIFT" in v for v in broken["violations"]))

    def test_fast_lane_skips_cast_and_scale_only_when_both_locked(self) -> None:
        policy = BatchPolicy(allow_fast_lane_skip_cast_scale=True)
        fast = evaluate_fast_lane_next_stage(
            "stage_1_script", cast_preset_locked=True, scale_photo_locked=True, policy=policy
        )
        self.assertTrue(fast["fast_lane"])
        self.assertEqual(fast["next_stage"], "stage_4_storyboard")
        self.assertEqual(fast["skipped_stages"], ["stage_2_casting", "stage_3_scale"])

        std = evaluate_fast_lane_next_stage(
            "stage_1_script", cast_preset_locked=True, scale_photo_locked=False, policy=policy
        )
        self.assertFalse(std["fast_lane"])
        self.assertEqual(std["next_stage"], "stage_2_casting")

    def test_authorize_paid_dispatch_enforces_allowlist_and_daily_budget_fuse(self) -> None:
        policy = BatchPolicy(
            authorized_billing_open_ids=("ou_lead_01",),
            daily_budget_cap_cny=500.0,
            per_task_budget_cap_cny=60.0,
        )
        ok = authorize_paid_dispatch(
            stage="stage_5_video",
            reviewer_open_id="ou_lead_01",
            estimated_cost_cny=7.0,
            task_spent_cny=3.0,
            task_cap_cny=60.0,
            daily_spent_cny=100.0,
            policy=policy,
        )
        self.assertTrue(ok["allowed"])
        self.assertEqual(ok["projected_daily_spent_cny"], 107.0)

        denied_who = authorize_paid_dispatch(
            stage="stage_5_video",
            reviewer_open_id="ou_guest_99",
            estimated_cost_cny=7.0,
            task_spent_cny=3.0,
            task_cap_cny=60.0,
            daily_spent_cny=100.0,
            policy=policy,
        )
        self.assertFalse(denied_who["allowed"])
        self.assertIn("REVIEWER_NOT_IN_BILLING_ALLOWLIST", denied_who["reason"])

        denied_daily = authorize_paid_dispatch(
            stage="stage_6_final",
            reviewer_open_id="ou_lead_01",
            estimated_cost_cny=12.0,
            task_spent_cny=10.0,
            task_cap_cny=60.0,
            daily_spent_cny=495.0,
            policy=policy,
        )
        self.assertFalse(denied_daily["allowed"])
        self.assertIn("DAILY_BUDGET_FUSE_TRIPPED", denied_daily["reason"])

    def test_classify_revision_intent_routes_audio_and_jumpcut_to_zero_cost_remux(self) -> None:
        raw = "已完成终版，请复审签收！读音有错字，补给buji，12-13s还有个跳切直接删掉"
        self.assertTrue(extract_latest_user_feedback(raw).startswith("读音有错字"))
        r_audio = classify_revision_intent("stage_6_final", raw)
        self.assertEqual(r_audio["route"], REVISION_ROUTE_ZERO_COST_REMUX)
        self.assertEqual(r_audio["estimated_video_cost_cny"], 0.0)

        r_visual = classify_revision_intent("stage_6_final", "请复审！倒药片镜头左右手反了，需要重拍")
        self.assertEqual(r_visual["route"], REVISION_ROUTE_TARGETED_RESHOOT)
        self.assertTrue(r_visual["needs_visual_reshoot"])

    def test_build_feishu_review_card_structure(self) -> None:
        card = build_feishu_review_card(
            task_id="SYN-20260101-009",
            stage_label="第 6 关：看体检图 & 签收成片",
            status_kind="ready",
            summary="37s 终版已通过机器预检",
            table_url="https://example.feishu.cn/base/synthetic",
            spent_cny=22.5,
            daily_spent_cny=245.0,
            qa_summary="音画误差 +0.0003s · 全段配音正常",
            mention_open_id="ou_lead_01",
        )
        self.assertEqual(card["header"]["template"], "green")
        self.assertIn("SYN-20260101-009", card["header"]["title"]["content"])
        self.assertIn("<at id=ou_lead_01></at>", card["elements"][0]["content"])
        self.assertEqual(card["elements"][1]["actions"][0]["url"], "https://example.feishu.cn/base/synthetic")


if __name__ == "__main__":
    unittest.main()
