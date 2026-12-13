"""Synthetic unit tests for multi-video providers, Cinema SOP guards, and 11-column Employee View."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from video_factory.runtime_store import RuntimeFault, fingerprint
from video_factory.short_drama_feishu import (
    EMPLOYEE_VIEW_NAME,
    EMPLOYEE_VISIBLE_FIELDS,
    SYSTEM_ONLY_FIELDS,
    SYSTEM_VIEW_NAME,
    GateReviewEvent,
    ShortDramaFeishuError,
    ShortDramaTaskState,
    evaluate_gate_transition,
    export_feishu_bitable_schema,
)
from video_factory.short_drama_native import _sku_resolver
from video_factory.short_drama_video import (
    AUDIO_POLICY_NATIVE_FIRST,
    FORBIDDEN_AUDIO_POLICY_FULL_TTS_VC,
    normalize_video_provider,
    plan_video_generation,
    submit_video_block,
    validate_cinema_prompt_sop,
)


class ShortDramaEmployeeViewAndMultiModelTests(unittest.TestCase):
    def test_employee_view_puts_11_review_columns_left_and_hides_system_fields(self) -> None:
        schema = export_feishu_bitable_schema(
            project_prefix="SYN",
            task_table_name="短剧任务表 · 合成测试",
            sku_table_id="tblSkuSynth",
            cast_table_id="tblCastSynth",
        )
        self.assertEqual(schema["video_models"], ["MiniMax-H3", "Wan-2.6", "Seedance-2.0"])
        task_tbl = schema["tables"][2]
        field_names = [f["field_name"] for f in task_tbl["fields"]]
        # First 11 columns must exactly be the employee-facing fields (zero horizontal hunting)
        self.assertEqual(set(field_names[:11]), set(EMPLOYEE_VISIBLE_FIELDS))
        self.assertEqual(field_names[11:], list(SYSTEM_ONLY_FIELDS))

        actors_field = next(f for f in task_tbl["fields"] if f["field_name"] == "选用演员")
        self.assertEqual(actors_field["type"], 18)
        self.assertEqual(actors_field["property"], {"table_id": "tblCastSynth", "multiple": True})

        views = {v["view_name"]: v for v in task_tbl["views"]}
        self.assertIn(EMPLOYEE_VIEW_NAME, views)
        self.assertIn(SYSTEM_VIEW_NAME, views)
        self.assertEqual(views[EMPLOYEE_VIEW_NAME]["hidden_fields"], list(SYSTEM_ONLY_FIELDS))
        self.assertEqual(views[SYSTEM_VIEW_NAME]["hidden_fields"], [])

    def test_empty_gate_2_and_gate_4_blocked_when_asset_checks_fail(self) -> None:
        reviewers = ("ou_rev_synth",)
        state = ShortDramaTaskState(task_id="SYN-001", sku_id="SKU-SYN-01")
        state, _ = evaluate_gate_transition(
            state, GateReviewEvent("approve", "stage_1_script", reviewers[0], reviewers, state.revision)
        )
        self.assertEqual(state.current_stage, "stage_2_casting")

        with self.assertRaises(ShortDramaFeishuError) as ctx2:
            evaluate_gate_transition(
                state,
                GateReviewEvent(
                    "approve", "stage_2_casting", reviewers[0], reviewers, state.revision, actors_locked=False
                ),
            )
        self.assertEqual(ctx2.exception.code, "SHORT_DRAMA_ACTORS_REQUIRED")

        state, _ = evaluate_gate_transition(
            state,
            GateReviewEvent("approve", "stage_2_casting", reviewers[0], reviewers, state.revision, actors_locked=True),
        )
        state, _ = evaluate_gate_transition(
            state,
            GateReviewEvent(
                "approve", "stage_3_scale", reviewers[0], reviewers, state.revision, scale_lineup_locked=True
            ),
        )
        self.assertEqual(state.current_stage, "stage_4_storyboard")

        with self.assertRaises(ShortDramaFeishuError) as ctx4:
            evaluate_gate_transition(
                state,
                GateReviewEvent(
                    "approve", "stage_4_storyboard", reviewers[0], reviewers, state.revision, storyboard_ready=False
                ),
            )
        self.assertEqual(ctx4.exception.code, "SHORT_DRAMA_STORYBOARD_REQUIRED")

    def test_sku_resolver_propagates_retryable_runtime_fault(self) -> None:
        class FailingClient:
            def record(self, base: str, table: str, rid: str) -> dict:
                raise RuntimeFault("FEISHU_READ_TIMEOUT")

        resolver = _sku_resolver(FailingClient(), "baseSynth", "tblSkuSynth")
        assert resolver is not None
        with self.assertRaises(RuntimeFault) as ctx:
            resolver("recSkuSynth")
        self.assertEqual(str(ctx.exception), "FEISHU_READ_TIMEOUT")


class ShortDramaVideoRegistryAndSopTests(unittest.TestCase):
    def test_cinema_sop_blocks_film_brands_zipper_macro_and_tts_overwrite(self) -> None:
        good = validate_cinema_prompt_sop(
            "35mm film grain medium shot, natural acting dialogue, no background music, no subtitles."
        )
        self.assertTrue(good["passed"])
        self.assertEqual(good["audio_policy"], AUDIO_POLICY_NATIVE_FIRST)

        bad_brand = validate_cinema_prompt_sop(
            "35mm Kodak Vision3 mall shot, no background music, no subtitles."
        )
        self.assertFalse(bad_brand["passed"])
        self.assertTrue(any("SOP_FILM_BRAND_IN_PROMPT" in v for v in bad_brand["violations"]))

        bad_zip = validate_cinema_prompt_sop(
            "Extreme close-up zipper teeth macro shot, no background music, no subtitles."
        )
        self.assertFalse(bad_zip["passed"])
        self.assertTrue(any("SOP_MECHANICAL_ZIPPER_MACRO" in v for v in bad_zip["violations"]))

        with self.assertRaises(RuntimeFault) as ctx:
            validate_cinema_prompt_sop(
                "35mm film grain shot, no background music, no subtitles.",
                audio_policy=FORBIDDEN_AUDIO_POLICY_FULL_TTS_VC,
            )
        self.assertEqual(str(ctx.exception), "VIDEO_SOP_FULL_TTS_OVERWRITE_FORBIDDEN")

    def test_multi_provider_plan_and_idempotent_submission(self) -> None:
        self.assertEqual(normalize_video_provider("MiniMax-H3"), "minimax_h3")
        self.assertEqual(normalize_video_provider("Wan-2.6"), "wan_26")
        self.assertEqual(normalize_video_provider("Seedance-2.0"), "seedance_20")

        req = {
            "task_id": "SYN-20261213-001",
            "block_id": "B1",
            "provider": "Wan-2.6",
            "duration_sec": 5,
            "references": ["C01.jpg"],
            "prompt": "35mm film grain medium shot of woman adjusting waistband, no background music, no subtitles.",
        }
        plan = plan_video_generation(req)
        self.assertEqual(plan["provider"], "wan_26")
        self.assertEqual(plan["env_key"], "BAILIAN_API_KEY")
        self.assertEqual(plan["paid_model_calls"], 0)
        digest = fingerprint(plan)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "out"
            out_dir.mkdir(mode=0o700)
            os.chmod(out_dir, 0o700)
            calls: list[str] = []

            def fake_wan(p: dict, bdir: Path, key: str) -> dict:
                calls.append(p["provider"])
                return {"provider": "wan_26", "task_id": "wan-synth-123", "http_status": 200}

            receipt1 = submit_video_block(
                req, root, out_dir, digest, lambda env_name: "synthetic-key", providers={"wan_26": fake_wan}
            )
            receipt2 = submit_video_block(
                req, root, out_dir, digest, lambda env_name: "synthetic-key", providers={"wan_26": fake_wan}
            )
            self.assertEqual(calls, ["wan_26"])  # Strictly max 1 POST!
            self.assertEqual(receipt1["provider_task_id"], "wan-synth-123")
            self.assertEqual(receipt2["provider_task_id"], "wan-synth-123")


if __name__ == "__main__":
    unittest.main()
