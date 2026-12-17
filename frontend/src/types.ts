export type InferredType = "numeric" | "datetime" | "boolean" | "categorical" | "text";

export type FreshnessOption = "1_day" | "7_days" | "30_days" | "90_days" | "historical";

export type ValidityFormat =
  | "numeric"
  | "datetime"
  | "boolean"
  | "email"
  | "non_negative"
  | "positive"
  | "non_empty_string";

export type ComparisonOperator = "<=" | "<" | ">=" | ">" | "==" | "!=";

export type AccuracyRuleType = "range" | "allowed_values";

export type DimensionKey =
  | "completeness"
  | "uniqueness"
  | "validity"
  | "timeliness"
  | "consistency"
  | "accuracy";

export interface HealthResponse {
  status: string;
  gemini_configured: boolean;
  gemini_model: string;
  groq_configured: boolean;
  groq_model: string;
}

export interface ColumnProfile {
  name: string;
  inferred_type: InferredType;
  null_count: number;
  null_percentage: number;
  unique_count: number;
  unique_percentage: number;
  min_value: number | string | null;
  max_value: number | string | null;
}

export interface SheetInfo {
  name: string;
  row_count: number;
  col_count: number;
  is_empty: boolean;
}

export interface DatasetUploadResponse {
  dataset_id: string;
  filename: string;
  sheet_name: string | null;
  selected_sheet?: string | null;
  available_sheets?: SheetInfo[];
  warnings?: string[];
  row_count: number;
  col_count: number;
  overall_null_percentage: number;
  columns: ColumnProfile[];
  preview_rows: Record<string, unknown>[];
}

export interface ContextQuestionnaire {
  business_domain: string;
  custom_business_domain?: string | null;
  business_purpose: string;
  primary_key_column: string | null;
  date_column: string | null;
  freshness: FreshnessOption;
  critical_rules_notes: string | null;
}

export interface DimensionWeights {
  completeness: number;
  uniqueness: number;
  validity: number;
  consistency: number;
  accuracy: number;
  timeliness: number;
}

export interface DimensionRationales {
  completeness: string;
  uniqueness: string;
  validity: string;
  consistency: string;
  accuracy: string;
  timeliness: string;
}

export interface ValidityRule {
  id: string;
  enabled: boolean;
  column: string;
  expected_format: ValidityFormat;
  description: string;
}

export interface ConsistencyRule {
  id: string;
  enabled: boolean;
  left_col: string;
  operator: ComparisonOperator;
  right_col: string;
  description: string;
}

export interface AccuracyRule {
  id: string;
  enabled: boolean;
  column: string;
  rule_type: AccuracyRuleType;
  min_val: number | null;
  max_val: number | null;
  allowed_values: string[] | null;
  description: string;
}

export interface SuggestedRules {
  validity_checks: ValidityRule[];
  consistency_rules: ConsistencyRule[];
  accuracy_rules: AccuracyRule[];
}

export interface BlueprintResponse {
  blueprint_id: string;
  dataset_id: string;
  provider_used: "gemini" | "groq" | "default_fallback";
  model_used: string;
  fallback_triggered: boolean;
  fallback_reason: string | null;
  weights: DimensionWeights;
  overall_strategy: string;
  dimension_rationales: DimensionRationales;
  suggested_rules: SuggestedRules;
}

export interface ScoreRequest {
  blueprint_id: string;
  weights: DimensionWeights;
  rules: SuggestedRules;
  questionnaire: ContextQuestionnaire;
}

export interface DimensionIssue {
  column: string | null;
  message: string;
  fix?: CleaningSuggestion | null;
}

export interface CleaningSuggestion {
  id: string;
  label: string;
  columns: string[];
  affected_rows: number;
  can_remove_column: boolean;
}

export interface CleaningAction {
  id: string;
  action: "remove_rows" | "remove_column";
}

export interface CleaningSummary {
  source_run_id: string;
  original_score: number;
  original_rows: number;
  original_columns: number;
  remaining_rows: number;
  remaining_columns: number;
  retained_rows_sha256: string;
  filename: string;
  changes: (CleaningAction & { label: string; rows_removed: number; column_removed: string | null })[];
  skipped_checks: string[];
}

export interface DimensionResult {
  dimension: DimensionKey;
  status: "evaluated" | "not_applicable";
  score: number | null;
  configured_weight: number;
  effective_weight: number;
  summary: string;
  checked_count: number;
  failed_count: number;
  issues: DimensionIssue[];
}

export interface ColumnDiagnostic {
  name: string;
  inferred_type: string;
  null_percentage: number;
  unique_percentage: number;
  issue_count: number;
  issues: string[];
}

export interface QualityReportResponse {
  run_id: string;
  dataset_id: string;
  blueprint_id: string;
  overall_score: number;
  health_status: "Excellent" | "Good" | "Needs Attention" | "Critical";
  dimensions: DimensionResult[];
  column_diagnostics: ColumnDiagnostic[];
  provider_used: string;
  model_used: string;
  created_at: string;
  approved_config?: (ScoreRequest & {
    selected_sheet: string | null;
    filename: string;
    file_sha256: string;
    reference_utc: string;
    scoring_version: string;
    warnings: string[];
    cleaning?: CleaningSummary | null;
  }) | null;
}
