"""Measure the supplied workbook without writing uploads or application runs.

Default is local baseline only. --live additionally sends allowlisted metadata
and the fixed contexts below through the real planner. No preview or bounds.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from backend.config import BASE_DIR, get_settings
from backend.llm_service import build_prompt_payload, generate_blueprint
from backend.profiler import load_dataframe, profile_dataframe
from backend.schemas import ContextQuestionnaire, DimensionWeights, SuggestedRules
from backend.scoring import run_deterministic_scoring

BOOK = BASE_DIR / "datasets" / "Data Sample.xlsx"
# Exact header spelling follows the supplied export.
CONTEXTS = {
    "Power Connection": ("Utility operations", "Audit power application milestones and cycle times.",
                         "Receipt No", "Application Date",
                         "Application Verification Date must follow or equal Application Date. Load (KW) and Total Cycle Time (Days) must be non-negative."),
    "Water Connection": ("Water supply", "Review service connection milestones and missing hold remarks.",
                         "Application/ Reciept No", "Application Reciving date",
                         "Survey Date must be on or after Application Reciving date. Hold remarks may be blank when no hold occurred."),
    "Observations": ("Workplace inspection", "Evaluate inspection tracking records and closure chronology.",
                     "Visit ID", "Created On", "Closure Date should be on or after Visit Date Time. No. of Person must be non-negative."),
    "ZMM_PRPO_DATA": ("Procurement", "Review purchase request and order extracts.", None, None, None),
    "CEPC": ("Finance master data", "Review profit centre master records.", None, None, None),
    "ACDOCA": ("Financial reporting", "Inspect a journal export before reconciliation.", None, None, None),
    "Complaint Req": ("Customer service", "Review complaint counts by area and period.", None, None, None),
    "Dept Master": ("Organisation records", "Check department reference records.", None, None, None),
    "Zone Master": ("Organisation records", "Check zone reference records.", None, None, None),
}
REFERENCE = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)


def dims(report):
    return {d.dimension: d.score for d in report["dimensions"]}


def measure(name, df, profile, use_cloud, *, groq_only=False):
    domain, purpose, key, date, notes = CONTEXTS[name]
    q = ContextQuestionnaire(
        business_domain="Other", custom_business_domain=domain, business_purpose=purpose,
        primary_key_column=key, date_column=date, freshness="historical",
        critical_rules_notes=notes or "Possible one-column header shift. Prioritize structural checks only. Do not infer field comparisons or ranges.",
    )
    settings = get_settings()
    if groq_only:
        settings = settings.model_copy(update={"GEMINI_API_KEY": ""})
    payload = build_prompt_payload(profile, q)
    assert set(payload["dataset_summary"]) == {"row_count", "col_count"}
    assert all(set(c) == {"name", "inferred_type", "null_count", "null_percentage", "unique_count", "unique_percentage"}
               for c in payload["columns"])
    bp = generate_blueprint(profile, q, settings=settings, use_cloud=use_cloud)
    rules, weights = bp["suggested_rules"], bp["weights"]
    report = run_deterministic_scoring(df, profile, weights, rules, q, REFERENCE)
    assert report == run_deterministic_scoring(df, profile, weights, rules, q, REFERENCE)
    assert abs(sum(weights.model_dump().values()) - 100) < 1e-6
    assert abs(sum(d.effective_weight for d in report["dimensions"]) - 100) < 1e-6
    assert report["dimensions"][0].checked_count == df.size
    audit = {
        "sheet": name, "rows": len(df), "columns": df.shape[1],
        "missing_cells": report["dimensions"][0].failed_count,
        "structural_warning": bool(profile["warnings"]),
        "provider": bp["provider_used"], "model": bp["model_used"],
        "fallback": bp["fallback_reason"] if use_cloud else None,
        "key": key, "configured": weights.model_dump(),
        "effective": {d.dimension: d.effective_weight for d in report["dimensions"]},
        "scores": dims(report), "overall": report["overall_score"],
        "checks": {k: len(v) for k, v in rules.model_dump().items()},
    }
    # Save only aggregate outcomes and schema-level rule summaries. No model
    # prose, free-text enumerations, questionnaire text, row values or bounds.
    if use_cloud and bp["provider_used"] != "default_fallback":
        audit["rules"] = (
            [f"{v.column} ({v.expected_format.value})" for v in rules.validity_checks] +
            [f"{c.left_col} {c.operator.value} {c.right_col}" for c in rules.consistency_rules] +
            [f"{a.column} ({a.rule_type.value})" for a in rules.accuracy_rules]
        )
    print(name, audit["provider"], audit["overall"], audit["fallback"] or "", flush=True)
    return audit


def controlled_pair():
    """Inject one failure per dimension into a clean, fictional order control."""
    import pandas as pd

    n = 20
    clean = pd.DataFrame({
        "id": list(range(n)), "contact": [f"test{i}@example.invalid" for i in range(n)],
        "ordered": ["2026-12-10"] * n, "sent": ["2026-12-11"] * n, "quantity": [1] * n,
        "notes": ["ok"] * n,
    })
    defect = clean.copy()
    defect.loc[0, "notes"] = "-"
    defect.loc[1, "id"] = 0
    defect.loc[2, "contact"] = "invalid"
    defect.loc[3, "ordered"] = "2026-09-01"
    defect.loc[4, "sent"] = "2026-12-09"
    defect.loc[5, "quantity"] = -1
    rules = SuggestedRules.model_validate(dict(
        validity_checks=[dict(id="v", column="contact", expected_format="email", description="Email format")],
        consistency_rules=[dict(id="c", left_col="sent", operator=">=", right_col="ordered", description="Chronology")],
        accuracy_rules=[dict(id="a", column="quantity", rule_type="range", min_val=0, description="Non-negative")],
    ))
    weights = DimensionWeights(completeness=20, uniqueness=15, validity=20, timeliness=15, accuracy=15, consistency=15)
    q = ContextQuestionnaire(business_domain="Other", business_purpose="Verify orders",
                             primary_key_column="id", date_column="ordered", freshness="7_days")
    result = {}
    for label, df in (("clean", clean), ("defects", defect)):
        report = run_deterministic_scoring(df, profile_dataframe(df, "control", None), weights, rules, q, REFERENCE)
        result[label] = dict(overall=report["overall_score"], dimensions=dims(report))
        assert all(d.failed_count == (0 if label == "clean" else 1) for d in report["dimensions"])
    assert result["clean"]["overall"] == 100 and result["defects"]["overall"] == 95.83
    return result


def independent_review(summaries):
    """Cross-check workbook totals and the interpretation of two business rules."""
    import re
    from openpyxl import load_workbook

    def missing(value):
        if isinstance(value, str):
            return re.sub(r"[\s\u200b\ufeff]", " ", value).strip().lower() in {
                "", "na", "n/a", "none", "-", "null", "nan",
            }
        return value is None

    checks = {"rows": 0, "cells": 0, "missing": 0}
    book = load_workbook(BOOK, read_only=True, data_only=True)
    try:
        for entry in summaries:
            contents = list(book[entry["sheet"]].values)
            while contents and all(v is None for v in contents[-1]):
                contents.pop()
            header = [str(h).strip() for h in contents.pop(0)]
            columns = entry["columns"]
            assert all(all(v is None for v in row[columns:]) for row in contents)
            count = sum(missing(v) for row in contents for v in row[:columns])
            assert count == entry["missing_cells"] and len(contents) == entry["rows"]
            checks["rows"] += len(contents)
            checks["cells"] += len(contents) * columns
            checks["missing"] += count
            if entry["sheet"] == "Water Connection":
                checks["water_blank_columns"] = sum(
                    all(missing(row[i]) for row in contents) for i in range(columns)
                )
                checks["water_nbsp_only_columns"] = sum(
                    all(row[i] == "\xa0" for row in contents) for i in range(columns)
                )
            elif entry["sheet"] == "Observations":
                closure = header.index("Closure Date")
                visit = header.index("Visit Date Time")
                pairs = [(r[closure], datetime.strptime(r[visit], "%d %b %Y - %I:%M %p"))
                         for r in contents if not missing(r[closure]) and not missing(r[visit])]
                checks["observation_pairs"] = {
                    "both_populated": len(pairs), "missing_side": len(contents) - len(pairs),
                    "closures_at_midnight": sum(a.time() == datetime.min.time() for a, b in pairs),
                    "earlier_timestamp": sum(a < b for a, b in pairs),
                    "earlier_calendar_day": sum(a.date() < b.date() for a, b in pairs),
                }
    finally:
        book.close()
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Use cloud providers with metadata only")
    args = parser.parse_args()
    digest = hashlib.sha256(BOOK.read_bytes()).hexdigest()
    if digest != "1a9749518415351ae5d80130359ea4a8c18ee6d52c48dd8d3bc0e936266eb0de":
        raise ValueError("The sample workbook changed. Review headers and contexts before using this validation.")
    result = {"workbook_sha256": digest, "measured_utc": datetime.now(timezone.utc).isoformat(),
              "reference_utc": REFERENCE.isoformat(), "historical": True, "sheets": []}
    if not args.live:
        result["controlled_pair"] = controlled_pair()
    for name in CONTEXTS:
        df, _ = load_dataframe(BOOK, sheet_name=name)
        profile = profile_dataframe(df, BOOK.name, name)
        profile.pop("preview_rows")
        result["sheets"].append(measure(name, df, profile, args.live))
        if args.live and name == "Power Connection":
            result["repeat_power"] = [measure(name, df, profile, True) for _ in range(2)]
            result["groq_only_power"] = measure(name, df, profile, True, groq_only=True)
    assert sum(s["structural_warning"] for s in result["sheets"]) == 6
    if not args.live:
        result["independent_review"] = independent_review(result["sheets"])
    path = BASE_DIR / "docs" / ("planner_validation.json" if args.live else "workbook_validation.json")
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
