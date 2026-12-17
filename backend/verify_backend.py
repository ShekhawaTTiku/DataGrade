"""Automated verification script for upload, profiler, scoring math, and LLM fallback."""

from __future__ import annotations

import os
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

# Ensure project root is on sys.path when invoked as `python backend/verify_backend.py`
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def resolve_sample_csv() -> Path:
    """Return local sample_test_data.csv when present, otherwise bundled sales_orders.csv."""
    local_sample = PROJECT_ROOT / "sample_test_data.csv"
    if local_sample.is_file():
        return local_sample
    return PROJECT_ROOT / "frontend" / "src" / "sales_orders.csv"

from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.llm_service import (
    SYSTEM_PROMPT,
    build_default_fallback_output,
    build_prompt_payload,
    generate_blueprint,
)
from backend.main import app
from backend.profiler import load_dataframe, profile_file
from backend.schemas import (
    AccuracyRule,
    AccuracyRuleTypeEnum,
    BlueprintLLMOutput,
    ComparisonOperatorEnum,
    ConsistencyRule,
    ContextQuestionnaire,
    DimensionRationales,
    DimensionWeights,
    FreshnessOptionEnum,
    SuggestedRules,
    SuggestedRulesLLM,
    ValidityFormatEnum,
    ValidityRule,
)
from backend.scoring import run_deterministic_scoring


def assert_close(actual: float | None, expected: float, label: str, tol: float = 0.01) -> None:
    assert actual is not None, f"{label}: expected {expected}, got None"
    assert abs(actual - expected) <= tol, f"{label}: expected {expected} (+/-{tol}), got {actual}"


@contextmanager
def isolated_client():
    """Never let verification populate the user's database or upload folder."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend import database

    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT, prefix=".qa-api-") as tmp:
        url = "sqlite:///" + Path(tmp, "qa.db").as_posix()
        engine = create_engine(url, connect_args={"check_same_thread": False})
        with (
            patch.dict(os.environ, UPLOAD_DIR=tmp, DATABASE_URL=url, GEMINI_API_KEY="", GROQ_API_KEY=""),
            patch.object(database, "engine", engine),
            patch.object(database, "SessionLocal", sessionmaker(bind=engine)),
        ):
            get_settings.cache_clear()
            try:
                with TestClient(app) as client:
                    yield client
            finally:
                engine.dispose()
                get_settings.cache_clear()


def verify_profiler_and_upload(client: TestClient) -> tuple[str, dict]:
    sample_path = resolve_sample_csv()
    assert sample_path.exists(), f"Missing {sample_path}"

    direct_profile = profile_file(sample_path, "sample_test_data.csv")
    assert direct_profile["row_count"] == 20
    assert direct_profile["col_count"] == 7
    assert len(direct_profile["preview_rows"]) == 10
    assert_close(direct_profile["overall_null_percentage"], round((3 / 140) * 100, 2), "overall_null_percentage")

    health = client.get("/api/health")
    assert health.status_code == 200, f"Health failed: {health.text}"
    health_json = health.json()
    assert health_json["status"] == "ok"
    assert "GEMINI_API_KEY" not in health.text and "GROQ_API_KEY" not in health.text

    with sample_path.open("rb") as f:
        upload_resp = client.post(
            "/api/datasets/upload",
            files={"file": ("sample_test_data.csv", f, "text/csv")},
        )
    assert upload_resp.status_code == 200, f"Upload failed: {upload_resp.text}"
    upload_data = upload_resp.json()
    assert upload_data["row_count"] == 20
    assert upload_data["col_count"] == 7
    assert len(upload_data["preview_rows"]) == 10

    bad_resp = client.post(
        "/api/datasets/upload",
        files={"file": ("bad.txt", b"hello", "text/plain")},
    )
    assert bad_resp.status_code == 400, f"Expected 400 for .txt upload, got {bad_resp.status_code}"

    print("[PASS] Upload & profiler verification")
    return upload_data["dataset_id"], direct_profile


def verify_scoring_math(client: TestClient, dataset_id: str) -> None:
    sample_path = resolve_sample_csv()
    df, sheet_name = load_dataframe(sample_path)
    profile = profile_file(sample_path, "sample_test_data.csv")

    weights = DimensionWeights(
        completeness=20.0,
        uniqueness=15.0,
        validity=20.0,
        timeliness=15.0,
        consistency=15.0,
        accuracy=15.0,
    )
    rules = SuggestedRules(
        validity_checks=[
            ValidityRule(
                id="val_1",
                enabled=True,
                column="customer_email",
                expected_format=ValidityFormatEnum.email,
                description="Email format",
            ),
            ValidityRule(
                id="val_2",
                enabled=True,
                column="order_date",
                expected_format=ValidityFormatEnum.datetime,
                description="Order date format",
            ),
            ValidityRule(
                id="val_3",
                enabled=True,
                column="amount",
                expected_format=ValidityFormatEnum.non_negative,
                description="Non-negative amount",
            ),
        ],
        consistency_rules=[
            ConsistencyRule(
                id="con_1",
                enabled=True,
                left_col="ship_date",
                operator=ComparisonOperatorEnum.ge,
                right_col="order_date",
                description="Ship date >= order date",
            )
        ],
        accuracy_rules=[
            AccuracyRule(
                id="acc_1",
                enabled=True,
                column="amount",
                rule_type=AccuracyRuleTypeEnum.range,
                min_val=0.0,
                max_val=1000.0,
                description="Amount in [0, 1000]",
            ),
            AccuracyRule(
                id="acc_2",
                enabled=True,
                column="status",
                rule_type=AccuracyRuleTypeEnum.allowed_values,
                allowed_values=["completed", "pending", "shipped"],
                description="Allowed statuses",
            ),
        ],
    )
    questionnaire = ContextQuestionnaire(
        business_domain="Financial Reporting",
        business_purpose="Order reconciliation test",
        primary_key_column="order_id",
        date_column="order_date",
        freshness=FreshnessOptionEnum.thirty_days,
        critical_rules_notes="amount >= 0; ship_date >= order_date",
    )

    report = run_deterministic_scoring(
        df=df,
        profile=profile,
        weights=weights,
        rules=rules,
        questionnaire=questionnaire,
        reference_now=datetime(2026, 12, 11, 12, 0, 0),
    )

    dim_map = {d.dimension: d for d in report["dimensions"]}
    assert_close(dim_map["completeness"].score, 97.86, "completeness")
    assert_close(dim_map["uniqueness"].score, 95.00, "uniqueness")
    assert_close(dim_map["validity"].score, 93.10, "validity")
    assert_close(dim_map["timeliness"].score, 85.00, "timeliness")
    assert_close(dim_map["consistency"].score, 89.47, "consistency")
    assert_close(dim_map["accuracy"].score, 92.50, "accuracy")
    assert_close(report["overall_score"], 92.49, "overall_score")
    assert report["health_status"] == "Excellent"

    # Verify N/A weight re-normalization
    na_questionnaire = questionnaire.model_copy(
        update={"date_column": None, "freshness": FreshnessOptionEnum.historical}
    )
    na_report = run_deterministic_scoring(
        df=df,
        profile=profile,
        weights=weights,
        rules=SuggestedRules(validity_checks=rules.validity_checks),
        questionnaire=na_questionnaire,
    )
    na_map = {d.dimension: d for d in na_report["dimensions"]}
    assert na_map["timeliness"].status == "not_applicable"
    assert na_map["consistency"].status == "not_applicable"
    assert na_map["accuracy"].status == "not_applicable"
    eff_sum = round(sum(d.effective_weight for d in na_report["dimensions"]), 2)
    assert_close(eff_sum, 100.0, "re-normalized effective weight sum")

    # Verify end-to-end API scoring + GET run endpoint using mocked blueprint call (fast & deterministic)
    with patch("backend.main.generate_blueprint") as mock_bp:
        mock_bp.return_value = {
            "provider_used": "gemini",
            "model_used": "gemini-4-hydrogen",
            "fallback_triggered": False,
            "fallback_reason": None,
            "weights": weights,
            "overall_strategy": "Test strategy",
            "dimension_rationales": DimensionRationales(
                completeness="c",
                uniqueness="u",
                validity="v",
                consistency="co",
                accuracy="a",
                timeliness="t",
            ),
            "suggested_rules": rules,
        }
        bp_resp = client.post(
            f"/api/datasets/{dataset_id}/blueprint",
            json=questionnaire.model_dump(mode="json"),
        )
        assert bp_resp.status_code == 200, f"Blueprint API failed: {bp_resp.text}"
        bp_id = bp_resp.json()["blueprint_id"]

    with patch("backend.main.datetime") as clock:
        clock.now.return_value = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
        score_resp = client.post(
            f"/api/datasets/{dataset_id}/score",
            json={
                "blueprint_id": bp_id,
                "weights": weights.model_dump(),
                "rules": rules.model_dump(mode="json"),
                "questionnaire": questionnaire.model_dump(mode="json"),
            },
        )
    assert score_resp.status_code == 200, f"Score API failed: {score_resp.text}"
    score_json = score_resp.json()
    run_id = score_json["run_id"]
    assert_close(score_json["overall_score"], 92.49, "API overall_score")

    get_run_resp = client.get(f"/api/datasets/{dataset_id}/runs/{run_id}")
    assert get_run_resp.status_code == 200, f"GET run failed: {get_run_resp.text}"
    assert get_run_resp.json() == score_json

    print("[PASS] Deterministic 6-dimension scoring math & N/A re-normalization verified")


def verify_provider_fallback(profile: dict) -> None:
    settings = get_settings()
    questionnaire = ContextQuestionnaire(
        business_domain="Financial Reporting",
        business_purpose="Verify provider fallback chain",
        primary_key_column="order_id",
        date_column="order_date",
        freshness=FreshnessOptionEnum.thirty_days,
    )

    fake_llm_output = BlueprintLLMOutput(
        weights=DimensionWeights(
            completeness=25, uniqueness=20, validity=20, consistency=15, accuracy=10, timeliness=10
        ),
        overall_strategy="Mocked Groq fallback strategy.",
        dimension_rationales=DimensionRationales(
            completeness="c", uniqueness="u", validity="v", consistency="co", accuracy="a", timeliness="t"
        ),
        suggested_rules=SuggestedRulesLLM(),
    )

    # 1. Mock Gemini failure -> verify Groq fallback triggers cleanly
    active_settings = settings.model_copy(update={"GEMINI_API_KEY": "fake-gemini", "GROQ_API_KEY": "fake-groq"})
    with (
        patch("backend.llm_service.GeminiProvider.generate", side_effect=RuntimeError("Simulated 429 rate limit")),
        patch("backend.llm_service.GroqProvider.generate", return_value=fake_llm_output),
    ):
        fb_res = generate_blueprint(profile, questionnaire, settings=active_settings)
        assert fb_res["provider_used"] == "groq", f"Expected groq, got {fb_res['provider_used']}"
        assert fb_res["fallback_triggered"] is True
        assert "Simulated 429 rate limit" not in (fb_res["fallback_reason"] or "")
        assert "Gemini failed" in fb_res["fallback_reason"]

    # 2. Mock both failing -> verify graceful default fallback
    with (
        patch("backend.llm_service.GeminiProvider.generate", side_effect=RuntimeError("Gemini down")),
        patch("backend.llm_service.GroqProvider.generate", side_effect=RuntimeError("Groq down")),
    ):
        def_res = generate_blueprint(profile, questionnaire, settings=active_settings)
        assert def_res["provider_used"] == "default_fallback"
        assert def_res["fallback_triggered"] is True
        assert round(sum(def_res["weights"].model_dump().values()), 2) == 100.0
        assert len(def_res["suggested_rules"].validity_checks) >= 1

    # 3. Verify GroqProvider configures sufficient max_completion_tokens (>= 4096) for wide schemas
    from types import SimpleNamespace
    from backend.llm_service import GroqProvider

    captured_kwargs: dict = {}

    def fake_create(**kwargs):
        captured_kwargs.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=fake_llm_output.model_dump_json()))]
        )

    gp = GroqProvider(active_settings)
    with patch.object(gp.client.chat.completions, "create", side_effect=fake_create):
        gp.generate({"dataset_summary": {}, "columns": [], "questionnaire": {}})
    assert captured_kwargs.get("max_completion_tokens", 0) >= 4096, (
        f"Expected max_completion_tokens >= 4096, got {captured_kwargs.get('max_completion_tokens')}"
    )

    print("[PASS] Automatic Gemini -> Groq -> Default fallback verification")


def verify_other_domain_prompt_and_schema(profile: dict) -> None:
    # Blank custom_business_domain normalizes to None while preserving business_domain='Other'
    q_blank = ContextQuestionnaire(
        business_domain="Other",
        custom_business_domain="   ",
        business_purpose="Track customer ticket SLAs",
    )
    payload_blank = build_prompt_payload(profile, q_blank)
    assert "preview_rows" not in payload_blank
    assert payload_blank["questionnaire"]["business_domain"] == "Other"
    assert payload_blank["questionnaire"]["custom_business_domain"] is None

    # Non-empty custom_business_domain is trimmed cleanly
    q_custom = ContextQuestionnaire(
        business_domain="Other",
        custom_business_domain="  Healthcare Claims  ",
        business_purpose="Audit patient claim submissions",
    )
    payload_custom = build_prompt_payload(profile, q_custom)
    assert payload_custom["questionnaire"]["custom_business_domain"] == "Healthcare Claims"

    # Prompt guardrail explicitly instructs LLM to ignore irrelevant/prompt-like custom_business_domain and use purpose/columns
    prompt_lower = SYSTEM_PROMPT.lower()
    assert "custom_business_domain" in prompt_lower
    assert "ignore" in prompt_lower
    assert "relevant" in prompt_lower
    assert "business_purpose" in prompt_lower
    assert "prompt-like" in prompt_lower or "instructions" in prompt_lower

    # Default offline fallback handles Other cleanly
    fallback_out = build_default_fallback_output(profile, q_blank)
    assert round(sum(fallback_out.weights.model_dump().values()), 2) == 100.0

    print("[PASS] Other domain schema, payload normalization & LLM relevance guardrail verified")


def verify_multisheet_and_hardening(client: TestClient, csv_dataset_id: str) -> None:
    xlsx_path = PROJECT_ROOT / "datasets" / "Data Sample.xlsx"
    assert xlsx_path.exists(), f"Missing enterprise sample workbook: {xlsx_path}"

    # 1. CSV dataset should have selected_sheet=None, available_sheets=[], and reject /select-sheet
    csv_select = client.post(
        f"/api/datasets/{csv_dataset_id}/select-sheet",
        json={"sheet_name": "Sheet1"},
    )
    assert csv_select.status_code == 400, f"Expected 400 for CSV select-sheet, got {csv_select.status_code}"

    # 2. Upload multi-sheet workbook -> defaults to first non-empty sheet (ZMM_PRPO_DATA) with header-shift warning
    with xlsx_path.open("rb") as f:
        up_resp = client.post(
            "/api/datasets/upload",
            files={
                "file": (
                    "Data Sample.xlsx",
                    f,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
    assert up_resp.status_code == 200, f"XLSX upload failed: {up_resp.text}"
    up_data = up_resp.json()
    xlsx_id = up_data["dataset_id"]
    assert up_data["selected_sheet"] == "ZMM_PRPO_DATA"
    expected_sheets = [
        "ZMM_PRPO_DATA",
        "CEPC",
        "ACDOCA",
        "Water Connection",
        "Observations",
        "Power Connection",
        "Complaint Req",
        "Dept Master",
        "Zone Master",
    ]
    assert [s["name"] for s in up_data["available_sheets"]] == expected_sheets
    assert len(up_data["warnings"]) >= 1, "Expected header-shift warning on ZMM_PRPO_DATA"

    # 3. Missing sheet returns 404
    missing_resp = client.post(
        f"/api/datasets/{xlsx_id}/select-sheet",
        json={"sheet_name": "NO_SUCH_SHEET"},
    )
    assert missing_resp.status_code == 404, f"Expected 404 for unknown sheet, got {missing_resp.status_code}"

    # 4. Select Water Connection -> verify \xa0 remark columns detected as 100% null and no header-shift warning
    wc_resp = client.post(
        f"/api/datasets/{xlsx_id}/select-sheet",
        json={"sheet_name": "Water Connection"},
    )
    assert wc_resp.status_code == 200, f"Select Water Connection failed: {wc_resp.text}"
    wc_data = wc_resp.json()
    assert wc_data["selected_sheet"] == "Water Connection"
    assert wc_data["row_count"] == 9
    assert wc_data["col_count"] == 25
    assert wc_data["warnings"] == [], f"Unexpected warning on Water Connection: {wc_data['warnings']}"
    wc_cols = {c["name"]: c for c in wc_data["columns"]}
    for blank_remark in [
        "Remark (Hold after land survey)",
        "Hold at Offer letter/Billing approval",
        "Hold at HOD signature",
        "Hold for others reason",
    ]:
        assert wc_cols[blank_remark]["null_percentage"] == 100.0, (
            f"Expected 100.0% null for {blank_remark}, got {wc_cols[blank_remark]['null_percentage']}"
        )
    assert_close(wc_cols["Remark (Hold after Water survey)"]["null_percentage"], 88.89, "WC hold after water survey")

    # 5. Select Power Connection (non-first sheet) and score against it (must score 10 rows x 39 cols, NOT ZMM_PRPO_DATA)
    pc_resp = client.post(
        f"/api/datasets/{xlsx_id}/select-sheet",
        json={"sheet_name": "Power Connection"},
    )
    assert pc_resp.status_code == 200, f"Select Power Connection failed: {pc_resp.text}"
    pc_data = pc_resp.json()
    assert pc_data["selected_sheet"] == "Power Connection"
    assert pc_data["row_count"] == 10
    assert pc_data["col_count"] == 39

    weights = DimensionWeights(
        completeness=25, uniqueness=25, validity=20, timeliness=10, consistency=10, accuracy=10
    )
    pc_q = ContextQuestionnaire(
        business_domain="Other",
        custom_business_domain="Utility Operations",
        business_purpose="Track power connection SLAs",
        primary_key_column="Receipt No",
        date_column="Application Date",
        freshness=FreshnessOptionEnum.historical,
    )
    with patch("backend.main.generate_blueprint") as mock_bp:
        mock_bp.return_value = {
            "provider_used": "gemini",
            "model_used": "gemini-4-hydrogen",
            "fallback_triggered": False,
            "fallback_reason": None,
            "weights": weights,
            "overall_strategy": "Power Connection test strategy.",
            "dimension_rationales": DimensionRationales(
                completeness="c", uniqueness="u", validity="v", consistency="co", accuracy="a", timeliness="t"
            ),
            "suggested_rules": SuggestedRules(),
        }
        bp_resp = client.post(f"/api/datasets/{xlsx_id}/blueprint", json=pc_q.model_dump(mode="json"))
        assert bp_resp.status_code == 200
        bp_id = bp_resp.json()["blueprint_id"]

    score_resp = client.post(
        f"/api/datasets/{xlsx_id}/score",
        json={
            "blueprint_id": bp_id,
            "weights": weights.model_dump(),
            "rules": SuggestedRules().model_dump(mode="json"),
            "questionnaire": pc_q.model_dump(mode="json"),
        },
    )
    assert score_resp.status_code == 200, f"Power Connection score failed: {score_resp.text}"
    score_data = score_resp.json()
    dim_map = {d["dimension"]: d for d in score_data["dimensions"]}
    assert dim_map["completeness"]["checked_count"] == 390, (
        f"Expected 390 cells (10x39 Power Connection), got {dim_map['completeness']['checked_count']}"
    )
    assert dim_map["uniqueness"]["checked_count"] == 10
    assert dim_map["uniqueness"]["score"] == 100.0

    # 6. Empty sheet in .xlsx reports is_empty=True and returns 400 on /select-sheet
    import openpyxl

    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT, prefix=".qa-xlsx-") as tmp:
        empty_wb_path = Path(tmp) / "mixed.xlsx"
        wb = openpyxl.Workbook()
        ws_empty = wb.active
        ws_empty.title = "BlankTab"
        ws_data = wb.create_sheet("DataTab")
        ws_data.append(["col_a", "col_b"])
        ws_data.append([1, "ok"])
        wb.save(empty_wb_path)
        with empty_wb_path.open("rb") as f:
            mix_up = client.post(
                "/api/datasets/upload",
                files={"file": ("mixed.xlsx", f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            )
        assert mix_up.status_code == 200
        mix_data = mix_up.json()
        assert mix_data["selected_sheet"] == "DataTab"
        sheets_by_name = {s["name"]: s for s in mix_data["available_sheets"]}
        assert sheets_by_name["BlankTab"]["is_empty"] is True
        assert sheets_by_name["DataTab"]["is_empty"] is False
        empty_sel = client.post(
            f"/api/datasets/{mix_data['dataset_id']}/select-sheet",
            json={"sheet_name": "BlankTab"},
        )
        assert empty_sel.status_code == 400

    print("[PASS] Multi-sheet inspection, /select-sheet, \\xa0 missingness, header-shift warning & sheet-aware scoring verified")


def main() -> None:
    with isolated_client() as client:
        dataset_id, profile = verify_profiler_and_upload(client)
        verify_scoring_math(client, dataset_id)
        verify_provider_fallback(profile)
        verify_other_domain_prompt_and_schema(profile)
        if (PROJECT_ROOT / "datasets" / "Data Sample.xlsx").exists():
            verify_multisheet_and_hardening(client, dataset_id)
        else:
            print("[SKIP] Private acceptance workbook is unavailable.")
    print("ALL BACKEND VERIFICATIONS PASSED.")


if __name__ == "__main__":
    main()
