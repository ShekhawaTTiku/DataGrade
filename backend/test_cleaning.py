"""Offline, isolated end-to-end checks for original and cleaned scores."""
from __future__ import annotations

import csv
import io
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

from openpyxl import Workbook, load_workbook
from openpyxl.cell import Cell
from sqlalchemy import func, select

from backend import database
from backend.config import get_settings
from backend.llm_service import generate_blueprint
from backend.schemas import SuggestedRules
from backend.verify_backend import PROJECT_ROOT, isolated_client, resolve_sample_csv

NOW = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)


def fixes(report):
    return [issue["fix"] for d in report["dimensions"] for issue in d["issues"] if issue["fix"]]


def rows(fix_id):
    return {"id": fix_id, "action": "remove_rows"}


def column(fix_id):
    return {"id": fix_id, "action": "remove_column"}


class CleaningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sandbox = isolated_client()
        cls.client = cls.sandbox.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.sandbox.__exit__(None, None, None)

    def score(self, data, filename="orders.csv", *, rules=None, sheet=None, **answers):
        if isinstance(data, str):
            data = data.encode()
        upload = self.client.post("/api/datasets/upload", files={"file": (filename, data)})
        self.assertEqual(upload.status_code, 200)
        self.dataset = upload.json()["dataset_id"]
        self.root = "/api/datasets/" + self.dataset
        self.path = get_settings().get_upload_dir() / (self.dataset + Path(filename).suffix.lower())
        if sheet:
            selected = self.client.post(self.root + "/select-sheet", json={"sheet_name": sheet})
            self.assertEqual(selected.status_code, 200)
        context = dict(business_domain="Other", business_purpose="Test copies", **answers)

        def plan(**kwargs):
            local = generate_blueprint(**kwargs)
            if rules is not None:
                local["suggested_rules"] = SuggestedRules.model_validate(rules)
            return local

        with patch("backend.main.generate_blueprint", side_effect=plan):
            proposal = self.client.post(self.root + "/blueprint?use_cloud=false", json=context).json()
        with patch("backend.main.datetime") as clock:
            clock.now.return_value = NOW
            response = self.client.post(self.root + "/score", json={
                "blueprint_id": proposal["blueprint_id"], "questionnaire": context,
                "rules": proposal["suggested_rules"], "weights": proposal["weights"],
            })
        self.assertEqual(response.status_code, 200)
        report = response.json()
        self.run = self.root + "/runs/" + report["run_id"]
        return report

    def clean(self, *actions):
        with patch("backend.main.generate_blueprint", side_effect=AssertionError("Unexpected planning")):
            result = self.client.post(self.run + "/clean", json={"actions": actions})
        self.assertEqual(result.status_code, 200, result.text[:200])
        report = result.json()
        self.copy_url = self.root + "/runs/" + report["run_id"]
        self.assertEqual(self.client.get(self.copy_url).json(), report)
        return report

    def download_csv(self):
        response = self.client.get(self.copy_url + "/download")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("text/csv"))
        self.assertEqual(response.headers["cache-control"], "no-store")
        return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))

    def test_clean_all_sample_keeps_original_and_reuses_approval(self):
        data = resolve_sample_csv().read_bytes()
        report = self.score(data, "orders.Jan.CSV", primary_key_column="order_id")
        self.assertEqual(report["overall_score"], 96.89)
        self.assertEqual(len(fixes(report)), 6)
        cleaned = self.clean(*(rows(f["id"]) for f in reversed(fixes(report))))
        self.assertEqual(cleaned["overall_score"], 100)
        self.assertNotEqual(cleaned["run_id"], report["run_id"])
        summary = cleaned["approved_config"]["cleaning"]
        self.assertEqual(summary["source_run_id"], report["run_id"])
        self.assertEqual(summary["filename"], "orders.Jan_cleaned.CSV")
        self.assertEqual((summary["remaining_rows"], summary["remaining_columns"]), (13, 7))
        self.assertEqual(sum(c["rows_removed"] for c in summary["changes"]), 7)
        self.assertEqual(len(self.download_csv()), 14)
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(self.client.get(self.run).json(), report)
        self.assertEqual(self.client.post(self.copy_url + "/clean", json={"actions": [rows("duplicates")]}).status_code, 409)
        for key in ("reference_utc", "weights", "rules", "questionnaire", "file_sha256", "blueprint_id"):
            self.assertEqual(cleaned["approved_config"][key], report["approved_config"][key])

    def test_selective_column_drop_unicode_filename_and_fresh_diagnostics(self):
        data = "id,comment,email\n001,\u00a0,invalid\n1,NA,a@b.c\n2,ok,b@a.c\n"
        original = self.score(data, "données 12.csv", primary_key_column="id")
        cleaned = self.clean(column("missing:1"))
        self.assertEqual([col["name"] for col in cleaned["column_diagnostics"]], ["id", "email"])
        self.assertEqual(cleaned["dimensions"][0]["checked_count"], 6)
        self.assertEqual(cleaned["dimensions"][2]["failed_count"], 1)
        self.assertEqual(self.download_csv(), [["id", "email"], ["001", "invalid"], ["1", "a@b.c"], ["2", "b@a.c"]])
        disposition = self.client.get(self.copy_url + "/download").headers["content-disposition"]
        self.assertIn("données 12_cleaned.csv", unquote(disposition))
        self.clean(rows("missing:1"))
        self.assertEqual(self.download_csv(), [["id", "comment", "email"], ["2", "ok", "b@a.c"]])
        self.assertEqual(self.client.get(self.run).json(), original)

    def test_dedup_keeps_first_surviving_key_and_preserves_unselected_missing_keys(self):
        self.score("key,note\n01,-\n01,first\n01,later\n,blank\nNA,different\n", primary_key_column="key")
        report = self.clean(rows("duplicates"), rows("missing:1"))
        self.assertEqual(self.download_csv()[1:], [["01", "first"], ["", "blank"], ["NA", "different"]])
        self.assertEqual(report["dimensions"][1]["failed_count"], 2)
        self.assertEqual([c["rows_removed"] for c in report["approved_config"]["cleaning"]["changes"]], [1, 1])

    def test_full_row_duplicates_normalize_blanks_without_rewriting_unselected_cells(self):
        self.score("x,y\n01,NA\n01,-\n01,\n1,0\n")
        self.clean(rows("duplicates"))
        self.assertEqual(self.download_csv(), [["x", "y"], ["01", "NA"], ["1", "0"]])

    def test_consistency_accuracy_validity_and_exact_freshness_overlap(self):
        rules = {
            "validity_checks": [dict(id="v", column="x", description="", expected_format="positive")],
            "consistency_rules": [dict(id="c", left_col="x", right_col="y", operator="<=", description="")],
            "accuracy_rules": [
                dict(id="n", column="x", rule_type="range", min_val=0, max_val=5, description=""),
                dict(id="s", column="status", rule_type="allowed_values", allowed_values=["ok"], description=""),
            ],
        }
        original = self.score(
            "x,y,status,at\n1,2,OK,2026-12-10T12:00:00Z\n-1,1,ok,2026-12-11\n"
            "6,2,ok,2026-12-11\n3,3,error,2026-12-11\n2,2,ok,2026-12-10T11:59:59Z\n"
            "1,1,ok,2026-12-11T12:00:01Z\n2,2,ok,wrong\n",
            rules=rules, date_column="at", freshness="1_day",
        )
        self.assertEqual({f["id"] for f in fixes(original)}, {
            "validity:v", "consistency:c", "accuracy:n", "accuracy:s", "stale", "future", "invalid_date",
        })
        result = self.clean(*(rows(f["id"]) for f in fixes(original)))
        self.assertEqual(result["overall_score"], 100)
        self.assertEqual(self.download_csv()[1:], [["1", "2", "OK", "2026-12-10T12:00:00Z"]])
        changes = result["approved_config"]["cleaning"]["changes"]
        self.assertEqual(sum(c["rows_removed"] for c in changes), 6)
        self.assertEqual(next(c for c in changes if c["id"] == "accuracy:n")["rows_removed"], 0)

    def test_auto_checks_remain_fixed_when_inferred_type_changes(self):
        self.score("x,y\n1,-\n2,-\n3,-\n4,ok\noops,ok\n", rules={})
        result = self.clean(rows("missing:1"))
        self.assertEqual(result["column_diagnostics"][0]["inferred_type"], "text")
        self.assertEqual(result["dimensions"][2]["score"], 50)
        self.assertEqual(result["column_diagnostics"][0]["unique_percentage"], 100)

    def test_dropped_rule_columns_are_disclosed_without_new_automatic_checks(self):
        rules = {
            "validity_checks": [dict(id="v", column="x", expected_format="numeric", description="")],
            "consistency_rules": [dict(id="c", left_col="x", right_col="y", operator="<=", description="")],
            "accuracy_rules": [dict(id="a", column="x", rule_type="range", min_val=0, description="")],
        }
        self.score("x,y\n,3\n1,2\n", rules=rules)
        result = self.clean(column("missing:0"))
        self.assertEqual(len(result["approved_config"]["cleaning"]["skipped_checks"]), 3)
        self.assertEqual([d["dimension"] for d in result["dimensions"] if d["status"] == "evaluated"],
                         ["completeness", "uniqueness"])

    def test_conflicting_row_filter_on_dropped_side_of_comparison_is_rejected(self):
        rules = {"consistency_rules": [
            dict(id="c", left_col="x", right_col="y", operator="<=", description=""),
        ]}
        result = self.score("x,y\n1,\n3,2\n", rules=rules)
        self.assertEqual(fixes(result)[1]["columns"], ["x", "y"])
        response = self.client.post(self.run + "/clean", json={
            "actions": [rows("consistency:c"), column("missing:1")]})
        self.assertEqual(response.status_code, 422)
        self.clean(column("missing:1"))
        self.assertEqual(self.download_csv(), [["x"], ["1"], ["3"]])

    def test_bad_actions_and_empty_results_never_append_a_run(self):
        report = self.score("key,date,x\n,2026-12-10,\n1,,x\n", primary_key_column="key", date_column="date")
        self.assertEqual([f["can_remove_column"] for f in fixes(report)], [False, False, True])
        with database.SessionLocal() as db:
            count = db.scalar(select(func.count()).select_from(database.QualityRun))
        for actions in ([], [rows("bad")], [rows("duplicates")], [column("missing:0")], [column("missing:1")],
                        [rows("missing:0"), rows("missing:1")], [column("missing:2"), rows("missing:2")],
                        [{"id": "missing:2", "action": "overwrite"}], [{**rows("missing:2"), "column": "key"}]):
            self.assertEqual(self.client.post(self.run + "/clean", json={"actions": actions}).status_code, 422)
        self.assertEqual(self.client.get(self.run + "/download").status_code, 409)
        with database.SessionLocal() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(database.QualityRun)), count)
        self.score("x,y\n2,\n,1\n")
        self.assertEqual(self.client.post(self.run + "/clean", json={
            "actions": [column("missing:0"), column("missing:1")]}).status_code, 422)

    def test_no_findings_and_changed_source(self):
        self.assertEqual(fixes(self.score("x,y\n1,2\n")), [])
        self.score("x,y\n1,2\n1,2\n")
        self.clean(rows("duplicates"))
        url = self.copy_url.replace(self.dataset, "unrelated")
        self.assertEqual(self.client.get(url + "/download").status_code, 404)
        self.path.write_bytes(b"x,y\n2,3\n")
        for expected in (409, 404):
            self.assertEqual(self.client.get(self.copy_url + "/download").status_code, expected)
            self.assertEqual(self.client.post(self.run + "/clean", json={"actions": [rows("duplicates")]}).status_code, expected)
            self.path.unlink(missing_ok=True)

    def test_xlsx_uses_scored_sheet_even_after_switch_and_writes_literal_text(self):
        content = io.BytesIO()
        book = Workbook()
        book.active.title = "Other"
        book.active.append(["unrelated"])
        book.active.append([7])
        sheet = book.create_sheet("Chosen")
        sheet.append(["id", "formula-like", "note", "ordered"])
        literal = Cell(sheet, value="=1+2")
        literal.data_type = "s"
        sheet.append(["001", literal, "ok", datetime(2026, 1, 1)])
        sheet.append(["002", "ok", "\u200b", datetime(2026, 2, 1)])
        book.save(content)
        self.score(content.getvalue(), "many.parts.xlsx", sheet="Chosen")
        cleaned = self.clean(rows("missing:2"))
        self.assertEqual(cleaned["approved_config"]["cleaning"]["filename"], "many.parts_cleaned.xlsx")
        self.client.post(self.root + "/select-sheet", json={"sheet_name": "Other"})
        self.assertEqual(self.client.post(self.run + "/clean", json={"actions": [rows("missing:2")]}).status_code, 409)
        downloaded = self.client.get(self.copy_url + "/download")
        self.assertEqual(downloaded.status_code, 200)
        self.assertIn("spreadsheetml.sheet", downloaded.headers["content-type"])
        result = load_workbook(io.BytesIO(downloaded.content))
        self.assertEqual(result.sheetnames, ["Chosen"])
        self.assertEqual(result.active["B2"].data_type, "s")
        self.assertEqual(list(result.active.values), [
            ("id", "formula-like", "note", "ordered"), ("001", "=1+2", "ok", datetime(2026, 1, 1)),
        ])
        self.assertEqual(self.path.read_bytes(), content.getvalue())


if __name__ == "__main__":
    unittest.main()
