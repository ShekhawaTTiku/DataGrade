from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ValidityFormatEnum(str, Enum):
    numeric = "numeric"
    datetime = "datetime"
    boolean = "boolean"
    email = "email"
    non_negative = "non_negative"
    positive = "positive"
    non_empty_string = "non_empty_string"


class ComparisonOperatorEnum(str, Enum):
    le = "<="
    lt = "<"
    ge = ">="
    gt = ">"
    eq = "=="
    ne = "!="


class AccuracyRuleTypeEnum(str, Enum):
    range = "range"
    allowed_values = "allowed_values"


class FreshnessOptionEnum(str, Enum):
    one_day = "1_day"
    seven_days = "7_days"
    thirty_days = "30_days"
    ninety_days = "90_days"
    historical = "historical"


# === Strict LLM Output Contracts ===


class DimensionWeights(BaseModel):
    completeness: float = Field(ge=0.0, le=100.0)
    uniqueness: float = Field(ge=0.0, le=100.0)
    validity: float = Field(ge=0.0, le=100.0)
    consistency: float = Field(ge=0.0, le=100.0)
    accuracy: float = Field(ge=0.0, le=100.0)
    timeliness: float = Field(ge=0.0, le=100.0)


class DimensionRationales(BaseModel):
    completeness: str
    uniqueness: str
    validity: str
    consistency: str
    accuracy: str
    timeliness: str


class ValidityRuleLLM(BaseModel):
    column: str
    expected_format: ValidityFormatEnum
    description: str


class ConsistencyRuleLLM(BaseModel):
    left_col: str
    operator: ComparisonOperatorEnum
    right_col: str
    description: str


class AccuracyRuleLLM(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    column: str
    rule_type: AccuracyRuleTypeEnum
    min_val: Optional[float] = None
    max_val: Optional[float] = None
    allowed_values: Optional[list[str]] = None
    description: str


class SuggestedRulesLLM(BaseModel):
    validity_checks: list[ValidityRuleLLM] = Field(default_factory=list)
    consistency_rules: list[ConsistencyRuleLLM] = Field(default_factory=list)
    accuracy_rules: list[AccuracyRuleLLM] = Field(default_factory=list)


class BlueprintLLMOutput(BaseModel):
    """Strict schema enforced on Gemini and Groq responses."""

    weights: DimensionWeights
    overall_strategy: str
    dimension_rationales: DimensionRationales
    suggested_rules: SuggestedRulesLLM


# === Post-Processed UI/API Rule Models ===


class ValidityRule(ValidityRuleLLM):
    id: str
    enabled: bool = True


class ConsistencyRule(ConsistencyRuleLLM):
    id: str
    enabled: bool = True


class AccuracyRule(AccuracyRuleLLM):
    id: str
    enabled: bool = True


class SuggestedRules(BaseModel):
    validity_checks: list[ValidityRule] = Field(default_factory=list)
    consistency_rules: list[ConsistencyRule] = Field(default_factory=list)
    accuracy_rules: list[AccuracyRule] = Field(default_factory=list)


# === REST API Request & Response Contracts ===


class HealthResponse(BaseModel):
    status: str = "ok"
    gemini_configured: bool
    gemini_model: str
    groq_configured: bool
    groq_model: str


class ColumnProfile(BaseModel):
    name: str
    inferred_type: Literal["numeric", "datetime", "boolean", "categorical", "text"]
    null_count: int
    null_percentage: float
    unique_count: int
    unique_percentage: float
    min_value: Optional[int | float | str] = None
    max_value: Optional[int | float | str] = None


class SheetInfo(BaseModel):
    name: str
    row_count: int
    col_count: int
    is_empty: bool


class SelectSheetRequest(BaseModel):
    sheet_name: str = Field(min_length=1, max_length=255)


class DatasetUploadResponse(BaseModel):
    dataset_id: str
    filename: str
    sheet_name: Optional[str] = None
    selected_sheet: Optional[str] = None
    available_sheets: list[SheetInfo] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    row_count: int
    col_count: int
    overall_null_percentage: float
    columns: list[ColumnProfile]
    preview_rows: list[dict[str, Any]]


class ContextQuestionnaire(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    business_domain: str = Field(min_length=1, max_length=120)
    custom_business_domain: Optional[str] = Field(default=None, max_length=200)
    business_purpose: str = Field(min_length=1, max_length=1000)
    primary_key_column: Optional[str] = None
    date_column: Optional[str] = None
    freshness: FreshnessOptionEnum = FreshnessOptionEnum.historical
    critical_rules_notes: Optional[str] = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def normalize_context(self) -> "ContextQuestionnaire":
        if self.business_domain != "Other" or not self.custom_business_domain:
            self.custom_business_domain = None
        self.critical_rules_notes = self.critical_rules_notes or None
        self.primary_key_column = self.primary_key_column or None
        self.date_column = self.date_column or None
        if not self.date_column:
            self.freshness = FreshnessOptionEnum.historical
        return self


class BlueprintResponse(BaseModel):
    blueprint_id: str
    dataset_id: str
    provider_used: Literal["gemini", "groq", "default_fallback"]
    model_used: str
    fallback_triggered: bool
    fallback_reason: Optional[str] = None
    weights: DimensionWeights
    overall_strategy: str
    dimension_rationales: DimensionRationales
    suggested_rules: SuggestedRules


class ScoreRequest(BaseModel):
    blueprint_id: str
    weights: DimensionWeights
    rules: SuggestedRules
    questionnaire: ContextQuestionnaire

    @model_validator(mode="after")
    def valid_total(self) -> "ScoreRequest":
        if abs(sum(self.weights.model_dump().values()) - 100.0) > 1e-6:
            raise ValueError("Weights must total 100%. Normalize the weights before scoring.")
        return self


class CleaningAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=100)
    action: Literal["remove_rows", "remove_column"]


class CleaningRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actions: list[CleaningAction] = Field(min_length=1)

    @model_validator(mode="after")
    def distinct_actions(self) -> "CleaningRequest":
        if len({item.id for item in self.actions}) != len(self.actions):
            raise ValueError("Choose only one action per finding.")
        return self


class CleaningChange(CleaningAction):
    label: str
    rows_removed: int
    column_removed: str | None = None


class CleaningSummary(BaseModel):
    source_run_id: str
    original_score: float
    original_rows: int
    original_columns: int
    remaining_rows: int
    remaining_columns: int
    retained_rows_sha256: str
    filename: str
    changes: list[CleaningChange]
    skipped_checks: list[str]


class ApprovedConfiguration(ScoreRequest):
    selected_sheet: Optional[str]
    filename: str
    file_sha256: str
    reference_utc: str
    scoring_version: str
    warnings: list[str]
    cleaning: CleaningSummary | None = None


class CleaningSuggestion(BaseModel):
    id: str
    label: str
    columns: list[str]
    affected_rows: int
    can_remove_column: bool = False


class DimensionIssue(BaseModel):
    column: Optional[str] = None
    message: str
    fix: CleaningSuggestion | None = None


class DimensionResult(BaseModel):
    dimension: Literal[
        "completeness",
        "uniqueness",
        "validity",
        "timeliness",
        "consistency",
        "accuracy",
    ]
    status: Literal["evaluated", "not_applicable"]
    score: Optional[float] = None
    configured_weight: float
    effective_weight: float
    summary: str
    checked_count: int
    failed_count: int
    issues: list[DimensionIssue] = Field(default_factory=list)


class ColumnDiagnostic(BaseModel):
    name: str
    inferred_type: str
    null_percentage: float
    unique_percentage: float
    issue_count: int
    issues: list[str] = Field(default_factory=list)


class QualityReportResponse(BaseModel):
    run_id: str
    dataset_id: str
    blueprint_id: str
    overall_score: float
    health_status: Literal["Excellent", "Good", "Needs Attention", "Critical"]
    dimensions: list[DimensionResult]
    column_diagnostics: list[ColumnDiagnostic]
    provider_used: str
    model_used: str
    created_at: str
    approved_config: Optional[ApprovedConfiguration] = None
