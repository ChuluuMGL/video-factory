"""Synthetic unit tests for Feishu 3-table short-drama schema, 6-gate state machine, and BGM contract.

Pure Python standard library with synthetic fixtures only (zero customer data,
credentials, external binaries, or network calls).
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from video_factory import cli as vf_cli
from video_factory.short_drama_feishu import (
    COMPLETED_STAGE_ID,
    COMPLETED_STAGE_LABEL,
    DECISION_APPROVED,
    DECISION_REJECTED,
    DECISION_STALE,
    GateReviewEvent,
    ShortDramaFeishuError,
    ShortDramaTaskState,
    evaluate_gate_transition,
    export_feishu_bitable_schema,
    plan_bgm_track,
)


class ShortDramaFeishuTests(unittest.TestCase):
    def test_export_feishu_bitable_schema_has_three_tables_and_six_gates(self) -> None:
        schema = export_feishu_bitable_schema()
        self.assertEqual(schema["table_count"], 3)
        self.assertEqual(schema["paid_model_calls"], 0)
        table_names = [t["table_name"] for t in schema["tables"]]
        self.assertEqual(table_names, ["品牌与SKU资产表", "演员与声卡库表", "短剧生产任务表"])

        task_table = schema["tables"][2]
        stage_field = next(f for f in task_table["fields"] if f["field_name"] == "审核阶段")
        option_names = [o["name"] for o in stage_field["property"]["options"]]
        self.assertEqual(len(option_names), 7)
        self.assertEqual(option_names[0], "第 1 关：定剧本")
        self.assertEqual(option_names[2], "第 3 关：定比例合照")
        self.assertEqual(option_names[5], "第 6 关：看体检图 & 签收成片")
        self.assertEqual(option_names[6], COMPLETED_STAGE_LABEL)

    def test_full_six_gate_progression_and_guards(self) -> None:
        reviewers = ("ou_reviewer_synth_01",)
        state = ShortDramaTaskState(task_id="SD-SYNTH-001", sku_id="SKU-SYNTH-01", budget_cap_cny=300.0)

        # Gate 1 -> Gate 2 -> Gate 3
        for stage in ("stage_1_script", "stage_2_casting"):
            state, _ = evaluate_gate_transition(
                state,
                GateReviewEvent("approve", stage, reviewers[0], reviewers, state.revision),
            )
        self.assertEqual(state.current_stage, "stage_3_scale")

        # Gate 3 blocks without ensemble height + product scale lineup lock
        with self.assertRaises(ShortDramaFeishuError) as ctx_scale:
            evaluate_gate_transition(
                state,
                GateReviewEvent("approve", "stage_3_scale", reviewers[0], reviewers, state.revision),
            )
        self.assertEqual(ctx_scale.exception.code, "SHORT_DRAMA_SCALE_LINEUP_REQUIRED")

        state, _ = evaluate_gate_transition(
            state,
            GateReviewEvent(
                "approve", "stage_3_scale", reviewers[0], reviewers, state.revision, scale_lineup_locked=True
            ),
        )
        self.assertEqual(state.current_stage, "stage_4_storyboard")

        # Gate 4 -> Gate 5 (still zero paid video execution authorized)
        state, _ = evaluate_gate_transition(
            state,
            GateReviewEvent("approve", "stage_4_storyboard", reviewers[0], reviewers, state.revision),
        )
        self.assertEqual(state.current_stage, "stage_5_video")
        self.assertFalse(state.billing_authorized)

        # Gate 5 blocks approval without billing authorization
        with self.assertRaises(ShortDramaFeishuError) as ctx_bill:
            evaluate_gate_transition(
                state,
                GateReviewEvent("approve", "stage_5_video", reviewers[0], reviewers, state.revision),
            )
        self.assertEqual(ctx_bill.exception.code, "SHORT_DRAMA_BILLING_NOT_AUTHORIZED")

        # Over-budget billing authorization is rejected
        with self.assertRaises(ShortDramaFeishuError) as ctx_cap:
            evaluate_gate_transition(
                state,
                GateReviewEvent(
                    "authorize_billing",
                    "stage_5_video",
                    reviewers[0],
                    reviewers,
                    state.revision,
                    projected_cost_cny=350.0,
                ),
            )
        self.assertEqual(ctx_cap.exception.code, "SHORT_DRAMA_BUDGET_EXCEEDED")

        # Authorize within budget, then require pilot approval before closing full batch
        state, _ = evaluate_gate_transition(
            state,
            GateReviewEvent(
                "authorize_billing",
                "stage_5_video",
                reviewers[0],
                reviewers,
                state.revision,
                projected_cost_cny=160.0,
            ),
        )
        with self.assertRaises(ShortDramaFeishuError) as ctx_pilot:
            evaluate_gate_transition(
                state,
                GateReviewEvent("approve", "stage_5_video", reviewers[0], reviewers, state.revision),
            )
        self.assertEqual(ctx_pilot.exception.code, "SHORT_DRAMA_PILOT_NOT_APPROVED")

        state, _ = evaluate_gate_transition(
            state,
            GateReviewEvent("approve_pilot", "stage_5_video", reviewers[0], reviewers, state.revision),
        )
        state, _ = evaluate_gate_transition(
            state,
            GateReviewEvent("approve", "stage_5_video", reviewers[0], reviewers, state.revision),
        )
        self.assertEqual(state.current_stage, "stage_6_final")

        # Gate 6 requires verified visual audit sheets + bundle SHA-256
        with self.assertRaises(ShortDramaFeishuError) as ctx_audit:
            evaluate_gate_transition(
                state,
                GateReviewEvent("approve", "stage_6_final", reviewers[0], reviewers, state.revision),
            )
        self.assertEqual(ctx_audit.exception.code, "SHORT_DRAMA_AUDIT_SHEETS_REQUIRED")

        state, patch_final = evaluate_gate_transition(
            state,
            GateReviewEvent(
                "approve",
                "stage_6_final",
                reviewers[0],
                reviewers,
                state.revision,
                audit_sheets_verified=True,
                bundle_sha256="b" * 64,
            ),
        )
        self.assertEqual(state.current_stage, COMPLETED_STAGE_ID)
        self.assertEqual(state.decision, DECISION_APPROVED)
        self.assertEqual(patch_final["审核阶段"], COMPLETED_STAGE_LABEL)
        self.assertEqual(patch_final["审核结论"], DECISION_APPROVED)

    def test_unauthorized_rejection_feedback_and_upstream_cascade(self) -> None:
        reviewers = ("ou_reviewer_synth_01",)
        state = ShortDramaTaskState(
            task_id="SD-SYNTH-002",
            sku_id="SKU-SYNTH-02",
            current_stage="stage_4_storyboard",
            revision=2,
            stage_statuses={
                "stage_1_script": "approved",
                "stage_2_casting": "approved",
                "stage_3_scale": "approved",
                "stage_4_storyboard": "pending",
            },
            scale_lineup_locked=True,
        )

        # Unauthorized open_id blocked
        with self.assertRaises(ShortDramaFeishuError) as ctx_auth:
            evaluate_gate_transition(
                state,
                GateReviewEvent("approve", "stage_4_storyboard", "ou_other_user", reviewers, 2),
            )
        self.assertEqual(ctx_auth.exception.code, "SHORT_DRAMA_UNAUTHORIZED_REVIEWER")

        # Stage skip blocked
        with self.assertRaises(ShortDramaFeishuError) as ctx_skip:
            evaluate_gate_transition(
                state,
                GateReviewEvent("approve", "stage_5_video", reviewers[0], reviewers, 2),
            )
        self.assertEqual(ctx_skip.exception.code, "SHORT_DRAMA_STAGE_SKIP_BLOCKED")

        # Rejection requires non-empty feedback
        with self.assertRaises(ShortDramaFeishuError) as ctx_fb:
            evaluate_gate_transition(
                state,
                GateReviewEvent("reject", "stage_4_storyboard", reviewers[0], reviewers, 2, feedback="   "),
            )
        self.assertEqual(ctx_fb.exception.code, "SHORT_DRAMA_REJECTION_NEEDS_FEEDBACK")

        rejected, patch_rej = evaluate_gate_transition(
            state,
            GateReviewEvent("reject", "stage_4_storyboard", reviewers[0], reviewers, 2, feedback="镜头 07 机位过远"),
        )
        self.assertEqual(rejected.decision, DECISION_REJECTED)
        self.assertEqual(rejected.revision, 3)
        self.assertEqual(patch_rej["审核意见"], "镜头 07 机位过远")

        # Stale revision blocked
        with self.assertRaises(ShortDramaFeishuError) as ctx_rev:
            evaluate_gate_transition(
                rejected,
                GateReviewEvent("approve", "stage_4_storyboard", reviewers[0], reviewers, 2),
            )
        self.assertEqual(ctx_rev.exception.code, "SHORT_DRAMA_STALE_REVISION")

        # Upstream revision at stage_2_casting cascades downstream gates to stale and unlocks scale lock
        cascaded, patch_stale = evaluate_gate_transition(
            rejected,
            GateReviewEvent(
                "upstream_revision",
                "stage_2_casting",
                reviewers[0],
                reviewers,
                3,
                feedback="更换女二定妆礼服",
            ),
        )
        self.assertEqual(cascaded.current_stage, "stage_2_casting")
        self.assertEqual(cascaded.decision, DECISION_STALE)
        self.assertEqual(cascaded.revision, 4)
        self.assertFalse(cascaded.scale_lineup_locked)
        self.assertEqual(cascaded.stage_statuses["stage_3_scale"], "stale")
        self.assertEqual(cascaded.stage_statuses["stage_4_storyboard"], "stale")
        self.assertEqual(patch_stale["审核结论"], DECISION_STALE)

    def test_plan_bgm_track_official_api_and_user_override(self) -> None:
        with self.assertRaises(ShortDramaFeishuError) as ctx_web:
            plan_bgm_track({"task_id": "SD-BGM-1", "mode": "official_api", "provider_profile": "browser_scrape"})
        self.assertEqual(ctx_web.exception.code, "BGM_UNATTENDED_API_REQUIRED")

        with self.assertRaises(ShortDramaFeishuError) as ctx_vocal:
            plan_bgm_track(
                {
                    "task_id": "SD-BGM-2",
                    "mode": "official_api",
                    "provider_profile": "licensed_instrumental_api_v1",
                    "commercial_rights_cleared": True,
                    "force_instrumental": False,
                    "target_duration_ms": 60000,
                    "emotional_arc": [{"start_ms": 0, "end_ms": 60000, "mood": "steady"}],
                }
            )
        self.assertEqual(ctx_vocal.exception.code, "BGM_VOCALS_NOT_ALLOWED_UNDER_DIALOGUE")

        api_plan = plan_bgm_track(
            {
                "task_id": "SD-BGM-3",
                "mode": "official_api",
                "provider_profile": "licensed_instrumental_api_v1",
                "commercial_rights_cleared": True,
                "force_instrumental": True,
                "target_duration_ms": 62000,
                "emotional_arc": [
                    {"start_ms": 0, "end_ms": 20000, "mood": "tense_minimal"},
                    {"start_ms": 20000, "end_ms": 48000, "mood": "rising_pulse"},
                    {"start_ms": 48000, "end_ms": 62000, "mood": "confident_resolution"},
                ],
                "estimated_cost_cny": 6.5,
                "budget_cap_cny": 20.0,
            }
        )
        self.assertTrue(api_plan["requires_billing_approval"])
        self.assertEqual(api_plan["paid_model_calls"], 0)
        self.assertEqual(len(api_plan["emotional_arc"]), 3)

        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "custom_score.wav"
            wav.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
            override = plan_bgm_track(
                {
                    "task_id": "SD-BGM-4",
                    "mode": "user_override_bgm",
                    "override_audio_path": "custom_score.wav",
                },
                base_dir=Path(tmp),
            )
            self.assertFalse(override["requires_billing_approval"])
            self.assertEqual(override["paid_model_calls"], 0)
            self.assertEqual(override["filename"], "custom_score.wav")
            self.assertEqual(len(override["sha256"]), 64)

    def test_cli_short_drama_feishu_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            schema_out = root / "schema.json"
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                rc = vf_cli.main(["short-drama-feishu", "schema", "--out", str(schema_out)])
            self.assertEqual(rc, 0)
            self.assertTrue(schema_out.is_file())
            self.assertEqual(json.loads(buf.getvalue())["table_count"], 3)

            state_path = root / "state.json"
            event_path = root / "event.json"
            state_path.write_text(
                json.dumps({"task_id": "SD-CLI-01", "sku_id": "SKU-CLI-01", "current_stage": "stage_1_script"}),
                encoding="utf-8",
            )
            event_path.write_text(
                json.dumps(
                    {
                        "action": "approve",
                        "stage": "stage_1_script",
                        "reviewer_open_id": "ou_cli_01",
                        "authorized_open_ids": ["ou_cli_01"],
                        "target_revision": 1,
                    }
                ),
                encoding="utf-8",
            )
            buf2 = io.StringIO()
            with patch("sys.stdout", buf2):
                rc2 = vf_cli.main(
                    ["short-drama-feishu", "transition", "--state", str(state_path), "--event", str(event_path)]
                )
            self.assertEqual(rc2, 0)
            res2 = json.loads(buf2.getvalue())
            self.assertEqual(res2["next_state"]["current_stage"], "stage_2_casting")
            self.assertEqual(res2["feishu_writeback_patch"]["审核阶段"], "第 2 关：定演员与声音")

            bgm_wav = root / "override.wav"
            bgm_wav.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
            bgm_req = root / "bgm.json"
            bgm_req.write_text(
                json.dumps(
                    {
                        "task_id": "SD-CLI-01",
                        "mode": "user_override_bgm",
                        "override_audio_path": "override.wav",
                    }
                ),
                encoding="utf-8",
            )
            buf3 = io.StringIO()
            with patch("sys.stdout", buf3):
                rc3 = vf_cli.main(["short-drama-feishu", "plan-bgm", "--request", str(bgm_req)])
            self.assertEqual(rc3, 0)
            res3 = json.loads(buf3.getvalue())
            self.assertEqual(res3["mode"], "user_override_bgm")
            self.assertEqual(res3["paid_model_calls"], 0)

            script_req = root / "script.json"
            script_req.write_text(
                json.dumps(
                    {
                        "task_id": "ALPHA-20261212-001",
                        "sku_id": "SKU-SYNTH-01",
                        "provider": "Gemini",
                        "creative_brief": "Synthetic office comedy reversal highlighting portable packaging.",
                        "sku_facts": {
                            "product_name": "Synthetic Fizz Bottle",
                            "category_and_size": "Food supplement, 60 tablets",
                            "selling_points_and_forbidden_words": "Portable amber bottle; no medical claims",
                        },
                        "target_duration_sec": 35,
                    }
                ),
                encoding="utf-8",
            )
            buf4 = io.StringIO()
            with patch("sys.stdout", buf4):
                rc4 = vf_cli.main(["short-drama-feishu", "plan-script", "--request", str(script_req)])
            self.assertEqual(rc4, 0)
            res4 = json.loads(buf4.getvalue())
            self.assertEqual(res4["provider"], "gemini")
            self.assertEqual(res4["paid_model_calls"], 0)
            self.assertEqual(len(res4["plan_sha256"]), 64)

    def test_schema_supports_auto_number_linked_sku_and_isolated_project_table(self) -> None:
        schema = export_feishu_bitable_schema(
            project_prefix="ALPHA",
            task_table_name="短剧任务表 · 示例项目A",
            sku_table_id="tblSkuSynthetic01",
        )
        self.assertEqual(schema["project_prefix"], "ALPHA")
        self.assertEqual(schema["script_models"], ["DeepSeek", "Gemini"])
        task_table = schema["tables"][2]
        self.assertEqual(task_table["table_name"], "短剧任务表 · 示例项目A")
        self.assertEqual(task_table["primary_key"], "任务编号")
        self.assertEqual(task_table["fields"][0]["field_name"], "任务编号")
        self.assertEqual(task_table["fields"][0]["type"], 20)
        self.assertEqual(task_table["fields"][0]["property"]["formula_expression"], "[自动编号]")
        by_name = {f["field_name"]: f for f in task_table["fields"]}
        self.assertEqual(by_name["自动编号"]["type"], 1005)
        self.assertEqual(by_name["自动编号"]["property"]["auto_serial"]["options"][0]["value"], "ALPHA-")
        self.assertIn("待审视频", by_name)
        self.assertIn("生成中", [o["name"] for o in by_name["审核结论"]["property"]["options"]])
        self.assertEqual(by_name["SKU编号"]["type"], 18)
        self.assertEqual(by_name["SKU编号"]["property"]["table_id"], "tblSkuSynthetic01")
        self.assertFalse(by_name["SKU编号"]["property"]["multiple"])
        self.assertIn("创意Brief", by_name)
        self.assertEqual([o["name"] for o in by_name["脚本模型"]["property"]["options"]], ["DeepSeek", "Gemini"])

        with self.assertRaises(ShortDramaFeishuError) as ctx:
            export_feishu_bitable_schema(project_prefix="BAD-PREFIX!")
        self.assertEqual(ctx.exception.code, "SHORT_DRAMA_INVALID_PROJECT_PREFIX")


if __name__ == "__main__":
    unittest.main()
