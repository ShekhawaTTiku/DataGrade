"""Offline regression tests. All databases and uploads are disposable."""
from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from sqlalchemy import create_engine, text

from backend import database
from backend.config import get_settings
from backend.llm_service import (
    build_groq_strict_schema, build_prompt_payload, generate_blueprint,
    post_process_blueprint, requires_local_planning,
)
from backend.profiler import (
    is_missing_series, parse_datetime_series, profile_dataframe, profile_file,
)
from backend.schemas import BlueprintLLMOutput, ContextQuestionnaire, DimensionWeights, SuggestedRules
from backend.scoring import classify_health_status, run_deterministic_scoring
from backend.verify_backend import PROJECT_ROOT, isolated_client

BOOK = PROJECT_ROOT / "datasets" / "Data Sample.xlsx"
CONTEXT = {"business_domain": "Other", "business_purpose": "Audit utility requests"}
WEIGHTS = dict(completeness=20, uniqueness=15, validity=20, timeliness=15, consistency=15, accuracy=15)
NOW = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)


def run(df, rules=None, weights=None, **answers):
    report = run_deterministic_scoring(
        df, profile_dataframe(df, "fixture.csv", None),
        DimensionWeights(**(weights or WEIGHTS)), SuggestedRules.model_validate(rules or {}),
        ContextQuestionnaire(**CONTEXT, **answers), reference_now=NOW,
    )
    return {d.dimension: d for d in report["dimensions"]}, report["overall_score"]


class ScoringTests(unittest.TestCase):
    def test_blank_sentinels_and_nonempty_falsey_values(self):
        blanks = [None, pd.NA, pd.NaT, float("nan"), "", " \xa0", "\u200b", "\ufeff",
                  "N/A", " na ", "NULL", "Nan", "none", "-", "\u3000"]
        series = pd.Series(blanks + [0, "0", False, "0.0", "Active"])
        self.assertEqual(is_missing_series(series).tolist(), [True] * len(blanks) + [False] * 5)
        dims, _ = run(pd.DataFrame({"value": series}))
        self.assertEqual(dims["completeness"].score, 25.0)

    def test_distinct_key_uses_all_rows(self):
        df = pd.DataFrame({"key": ["01", "1", None, "1", "-"], "x": [1, 2, 3, 2, 3]})
        dims, _ = run(df, primary_key_column="key")
        self.assertEqual(dims["uniqueness"].score, 40)
        self.assertEqual(dims["uniqueness"].failed_count, 3)
        self.assertEqual(run(df)[0]["uniqueness"].score, 60)

    def test_validity_and_accuracy_are_counted_per_nonmissing_check(self):
        df = pd.DataFrame({"value": ["₹1,100", "-2", "x", " ", "0"], "flag": ["yes", "no", "-", "?", "Y"]})
        rules = {
            "validity_checks": [
                dict(id="1", description="", column="value", expected_format="positive"),
                dict(id="2", description="", column="flag", expected_format="boolean"),
            ],
            "accuracy_rules": [
                dict(id="3", description="", column="value", rule_type="range", min_val=0, max_val=1100),
                dict(id="4", description="", column="flag", rule_type="allowed_values", allowed_values=["YES ", "y"]),
            ],
        }
        dims, _ = run(df, rules)
        for key in ("validity", "accuracy"):
            self.assertEqual((dims[key].checked_count, dims[key].score), (8, 50))

    def test_timeliness_exact_inclusive_boundary_malformed_future_and_missing(self):
        df = pd.DataFrame({"at": ["2026-12-10 17:30:00+05:30", "2026-12-10 11:59:59",
                                  "2026-12-11 12:00:00Z", "2026-12-11 12:00:01Z", "bad", None]})
        d = run(df, date_column="at", freshness="1_day")[0]["timeliness"]
        self.assertEqual((d.checked_count, d.failed_count, d.score), (5, 3, 40))
        self.assertEqual(len(d.issues), 3)
        self.assertIsNone(run(df, date_column="at", freshness="historical")[0]["timeliness"].score)
        for bad in (["-", None], ["invalid", "nonsense"]):
            self.assertEqual(run(pd.DataFrame({"at": bad}), date_column="at", freshness="7_days")[0]["timeliness"].score, 0)

    def test_date_guards(self):
        candidates = pd.Series(["1001", "2024", "08-01", "10:20", "0001-08-01", "14-Dec-2025", "2026-04-01"])
        self.assertEqual(parse_datetime_series(candidates).notna().tolist(), [False]*5 + [True]*2)

    def test_archival_date_does_not_overflow_timedelta(self):
        df = pd.DataFrame({"recorded": ["1678-03-02", "1700-11-30", "0001-01-01"]})
        result = run(df, date_column="recorded", freshness="30_days")[0]["timeliness"]
        self.assertEqual((result.score, result.failed_count, result.checked_count), (0, 3, 3))

    def test_injected_defects_reduce_every_dimension(self):
        from backend.validate_mvp import controlled_pair
        result = controlled_pair()
        self.assertEqual(result["clean"]["overall"], 100)
        self.assertEqual(result["defects"]["overall"], 95.83)
        self.assertEqual(result["defects"]["dimensions"], {
            "completeness": 99.17, "uniqueness": 95, "validity": 95,
            "timeliness": 95, "consistency": 95, "accuracy": 95,
        })

    def test_pair_comparisons_and_malformed_cells(self):
        rules = {"consistency_rules": [dict(id="c", description="", left_col="a", right_col="b", operator=">=")]}
        df = pd.DataFrame({"a": ["10", "2", "x", "3", "9", None], "b": ["2", "10", "8", "3", "7", "5"]})
        c = run(df, rules)[0]["consistency"]
        self.assertEqual((c.checked_count, c.failed_count, c.score), (5, 2, 60))
        df["a"] = None
        self.assertEqual(run(df, rules)[0]["consistency"].status, "not_applicable")

    def test_zero_active_weights_and_health_bands(self):
        w = {k: (100 if k == "accuracy" else 0) for k in WEIGHTS}
        dims, score = run(pd.DataFrame({"text": ["alpha", "alpha"]}), weights=w)
        self.assertEqual([d.effective_weight for d in dims.values()], [50, 50, 0, 0, 0, 0])
        self.assertEqual(score, 75.0)
        self.assertEqual([classify_health_status(i) for i in (49.99, 50, 69.99, 70, 84.99, 85)],
                         ["Critical", "Needs Attention", "Needs Attention", "Good", "Good", "Excellent"])

    def test_empty_and_all_missing_dataframes(self):
        for df in (pd.DataFrame({"x": []}), pd.DataFrame({"x": [None, None]})):
            dims, _ = run(df, primary_key_column="x")
            self.assertEqual(dims["completeness"].score, 0)
            self.assertEqual(dims["uniqueness"].score, 0)
            self.assertEqual(sum(d.effective_weight for d in dims.values()), 100)


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.q = ContextQuestionnaire(**CONTEXT)
        self.profile = profile_dataframe(
            pd.DataFrame({"Phone No": [1234567890, 9999999999], "name": ["PRIVATE_VALUE", "SAMPLE"]}),
            "private_filename.csv", None)
        self.settings = get_settings().model_copy(update={"GEMINI_API_KEY": "test-only", "GROQ_API_KEY": "test-only"})

    def test_exact_allowlist_on_both_provider_calls_and_private_error(self):
        self.profile["columns"][0]["raw_values"] = ["PRIVATE_VALUE"]
        payload = build_prompt_payload(self.profile, self.q)
        self.assertEqual(set(payload), {"dataset_summary", "columns", "questionnaire"})
        self.assertEqual(set(payload["dataset_summary"]), {"row_count", "col_count"})
        for c in payload["columns"]:
            self.assertEqual(set(c), {"name", "inferred_type", "null_count", "null_percentage", "unique_count", "unique_percentage"})
        for token in ("1234567890", "9999999999", "PRIVATE_VALUE", "private_filename", "preview_rows", "raw_values"):
            self.assertNotIn(token, json.dumps(payload))
        with patch("backend.llm_service.GeminiProvider") as primary, patch("backend.llm_service.GroqProvider") as backup:
            for provider in (primary, backup):
                provider.return_value.generate.side_effect = ValueError("DO_NOT_ECHO")
            result = generate_blueprint(self.profile, self.q, self.settings)
            for provider in (primary, backup):
                provider.return_value.generate.assert_called_once_with(payload)
            self.assertNotIn("DO_NOT_ECHO", result["fallback_reason"])

    def test_local_switch_and_sensitive_metadata_do_not_call_either_sdk(self):
        with patch("backend.llm_service.GeminiProvider") as primary, patch("backend.llm_service.GroqProvider") as backup:
            generate_blueprint(self.profile, self.q, self.settings, use_cloud=False)
            for private in ("person@example.invalid", "+91 90000 00000", "password=private", "https://example.invalid"):
                q = self.q.model_copy(update={"critical_rules_notes": private})
                self.assertTrue(requires_local_planning(build_prompt_payload(self.profile, q)))
                generate_blueprint(self.profile, q, self.settings)
            self.profile["columns"][0]["name"] = "person@example.invalid"
            generate_blueprint(self.profile, self.q, self.settings)
            primary.assert_not_called()
            backup.assert_not_called()

    def test_strict_nested_schema(self):
        def check(node):
            if isinstance(node, list):
                for sub in node:
                    check(sub)
            elif isinstance(node, dict):
                self.assertFalse(set(node) & {"$ref", "$defs", "default", "minimum", "maximum"})
                if node.get("type") == "object":
                    self.assertIs(node["additionalProperties"], False)
                    self.assertEqual(set(node["required"]), set(node["properties"]))
                for sub in node.values():
                    check(sub)
        check(build_groq_strict_schema(BlueprintLLMOutput))

    def test_rule_filtering_and_weight_correction(self):
        raw = BlueprintLLMOutput.model_validate({
            "weights": {k: 1 for k in WEIGHTS}, "overall_strategy": "",
            "dimension_rationales": {k: "" for k in WEIGHTS},
            "suggested_rules": {
                "validity_checks": [dict(column=c, expected_format="numeric", description="") for c in ["a", "a", "absent"]],
                "consistency_rules": [dict(left_col="a", right_col="a", operator="==", description="")],
                "accuracy_rules": [dict(column="a", rule_type="range", min_val=10, max_val=1, description=""),
                                   dict(column="a", rule_type="allowed_values", allowed_values=[" "], description="")],
            },
        })
        weights, rules = post_process_blueprint(raw, {"a"})
        self.assertAlmostEqual(sum(weights.model_dump().values()), 100)
        self.assertEqual([len(r) for r in rules.model_dump().values()], [1, 0, 0])


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sandbox = isolated_client()
        cls.client = cls.sandbox.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.sandbox.__exit__(None, None, None)

    def upload(self, data=b"key,qty\n01,10\n1,20\n", name="data.csv"):
        return self.client.post("/api/datasets/upload", files={"file": (name, data)})

    def plan(self, root):
        bp = self.client.post(root + "/blueprint?use_cloud=false", json=CONTEXT)
        self.assertEqual(bp.status_code, 200)
        result = bp.json()
        self.assertEqual(result["provider_used"], "default_fallback")
        return {"blueprint_id": result["blueprint_id"], "questionnaire": CONTEXT,
                "weights": result["weights"], "rules": result["suggested_rules"]}

    def test_csv_headers_encoding_missing_and_leading_zero(self):
        response = self.upload(" clé ,qty, \n01,1,-\n1,2,\n".encode("latin-1"))
        self.assertEqual(response.status_code, 200)
        cols = response.json()["columns"]
        self.assertEqual([c["name"] for c in cols], ["clé", "qty", "Unnamed_3"])
        self.assertEqual(cols[0]["unique_count"], 2)
        self.assertEqual(cols[2]["null_count"], 2)

    def test_reject_empty_unsupported_corrupt_and_oversized_without_orphans(self):
        settings = get_settings()
        before = set(settings.get_upload_dir().iterdir())
        for content, name in ((b"", "empty.csv"), (b"key\n", "headers.csv"), (b"not zipped", "bad.xlsx"),
                              (b"bad", "x.txt"), (b'x\n"bad', "malformed.csv")):
            self.assertEqual(self.upload(content, name).status_code, 400)
        with patch.object(settings, "MAX_UPLOAD_MB", 1):
            self.assertEqual(self.upload(b"a"*1048577).status_code, 413)
        self.assertEqual(set(settings.get_upload_dir().iterdir()), before)
        self.assertEqual(self.client.get("/api/unknown").status_code, 404)

    def test_context_and_score_validation(self):
        root = "/api/datasets/" + self.upload().json()["dataset_id"]
        for changes in ({"date_column": "nope"}, {"primary_key_column": "nope"},
                        {"business_purpose": "  "}, {"preview_rows": []}):
            self.assertEqual(self.client.post(root+"/blueprint", json={**CONTEXT, **changes}).status_code, 422)
        request = self.plan(root)
        invalid = copy.deepcopy(request)
        invalid["rules"]["validity_checks"][0]["column"] = "qty"
        self.assertEqual(self.client.post(root+"/score", json=invalid).status_code, 422)
        for value in [0, -1, 101, 24.99]:
            invalid = copy.deepcopy(request)
            invalid["weights"]["completeness"] = value
            self.assertEqual(self.client.post(root+"/score", json=invalid).status_code, 422)
        invalid = copy.deepcopy(request)
        invalid["questionnaire"]["business_purpose"] = "Changed"
        self.assertEqual(self.client.post(root+"/score", json=invalid).status_code, 409)
        other = "/api/datasets/" + self.upload().json()["dataset_id"]
        self.assertEqual(self.client.post(other+"/score", json=request).status_code, 404)

    def test_file_changed_or_removed(self):
        dataset = self.upload().json()["dataset_id"]
        root = "/api/datasets/" + dataset
        request = self.plan(root)
        path = get_settings().get_upload_dir() / (dataset+".csv")
        path.write_bytes(b"key,qty\nX,1")
        self.assertEqual(self.client.post(root+"/score", json=request).status_code, 409)
        path.unlink()
        self.assertEqual(self.client.post(root+"/score", json=request).status_code, 404)

    def test_retention_requires_exact_id_and_leaves_other_uploads(self):
        from backend.retention import review
        dataset = self.upload().json()["dataset_id"]
        other = self.upload().json()["dataset_id"]
        root = "/api/datasets/" + dataset
        report = self.client.post(root+"/score", json=self.plan(root)).json()
        path = get_settings().get_upload_dir() / (dataset+".csv")
        with database.SessionLocal() as db:
            summary = review(db, dataset)
            self.assertEqual(summary["quality_runs"], 1)
            self.assertEqual(summary["blueprints"], 1)
            self.assertTrue(path.exists())
            with self.assertRaises(ValueError):
                review(db, "not-a-dataset", remove=True)
            with patch.object(db, "commit", side_effect=RuntimeError("rollback")):
                with self.assertRaises(RuntimeError):
                    review(db, dataset, remove=True)
            self.assertTrue(path.exists())
            self.assertEqual(review(db, dataset, remove=True), summary)
            self.assertFalse(path.exists())
            self.assertIsNone(db.get(database.QualityRun, report["run_id"]))
            self.assertIsNone(db.get(database.Blueprint, report["blueprint_id"]))
            self.assertIsNotNone(db.get(database.Dataset, other))

    @unittest.skipUnless(BOOK.is_file(), "requires the private workbook")
    def test_all_sheets_and_immutable_run_across_switches(self):
        original = BOOK.read_bytes()
        response = self.upload(original, BOOK.name).json()
        root = "/api/datasets/" + response["dataset_id"]
        expected = {
            "ZMM_PRPO_DATA": (16, 25, 16.50), "CEPC": (14, 50, 79.29), "ACDOCA": (17, 194, 56.19),
            "Water Connection": (9, 25, 36.00), "Observations": (10, 24, 18.75),
            "Power Connection": (10, 39, 22.56), "Complaint Req": (9, 67, 20.23),
            "Dept Master": (9, 28, 10.71), "Zone Master": (7, 12, 10.71),
        }
        history = {}
        previous = None
        for name, (rows, cols, missing) in expected.items():
            profile = self.client.post(root+"/select-sheet", json={"sheet_name": name}).json()
            self.assertEqual((profile["row_count"], profile["col_count"], profile["overall_null_percentage"]),
                             (rows, cols, missing))
            self.assertEqual(bool(profile["warnings"]), name not in {"Power Connection", "Water Connection", "Observations"})
            if previous:
                self.assertEqual(self.client.post(root+"/score", json=previous).status_code, 409)
            request = self.plan(root)
            request["weights"] = WEIGHTS
            request["rules"]["validity_checks"][0]["enabled"] = False
            previous = request
            scored = self.client.post(root+"/score", json=request)
            self.assertEqual(scored.status_code, 200)
            report = scored.json()
            config = report["approved_config"]
            self.assertEqual(config["selected_sheet"], name)
            self.assertEqual(config["file_sha256"], hashlib.sha256(original).hexdigest())
            for k, v in request.items():
                if k != "questionnaire":
                    self.assertEqual(config[k], v)
            self.assertEqual(config["reference_utc"], report["created_at"])
            self.assertEqual(report["dimensions"][0]["checked_count"], rows * cols)
            self.assertAlmostEqual(sum(d["effective_weight"] for d in report["dimensions"]), 100)
            self.assertEqual(len(report["column_diagnostics"]), cols)
            history[report["run_id"]] = report
        for run_id, report in history.items():
            self.assertEqual(self.client.get(root+"/runs/"+run_id).json(), report)
        self.assertEqual(BOOK.read_bytes(), original)


class MigrationTests(unittest.TestCase):
    def test_upgrade_twice_preserves_prior_runs(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT, prefix=".qa-migrate-") as tmp:
            engine = create_engine("sqlite:///" + Path(tmp, "prior.db").as_posix())
            try:
                database.Base.metadata.create_all(engine)
                with engine.begin() as conn:
                    for table, column in (("datasets", "file_sha256"), ("datasets", "selected_sheet"),
                                          ("datasets", "available_sheets_json"), ("blueprints", "source_sheet"),
                                          ("quality_runs", "approved_config_json")):
                        conn.execute(text(f"ALTER TABLE {table} DROP COLUMN {column}"))
                    conn.execute(text("INSERT INTO datasets VALUES ('d','a.xlsx','a.xlsx','Tab',2,1,'{}',CURRENT_TIMESTAMP)"))
                    conn.execute(text("INSERT INTO quality_runs VALUES ('r','d','b',80,'[]','[]',CURRENT_TIMESTAMP)"))
                with patch.object(database, "engine", engine):
                    database.init_db()
                    database.init_db()
                with database.Session(engine) as session:
                    from backend.main import get_quality_run
                    self.assertEqual(session.get(database.Dataset, "d").selected_sheet, "Tab")
                    report = get_quality_run("d", "r", session)
                    self.assertEqual(report.overall_score, 80)
                    self.assertIsNone(report.approved_config)
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
