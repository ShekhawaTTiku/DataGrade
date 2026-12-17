import { useState } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { cleanDataset, downloadCleaned } from "../../api";
import type { DimensionIssue, QualityReportResponse } from "../../types";
import CleaningPanel from "../CleaningPanel";
import DashboardStep from "../DashboardStep";

vi.mock("../../api", () => ({ cleanDataset: vi.fn(), downloadCleaned: vi.fn() }));

function issue(id: string, label: string, column: string, affected_rows: number, can_remove_column = false): DimensionIssue {
  return { column, message: label, fix: { id, label, columns: [column], affected_rows, can_remove_column } };
}

const original: QualityReportResponse = {
  run_id: "source", dataset_id: "ds", blueprint_id: "bp", overall_score: 80, health_status: "Good",
  column_diagnostics: [], provider_used: "default_fallback", model_used: "test", created_at: "2026-12-12",
  dimensions: [{
    dimension: "completeness", status: "evaluated", score: 80, configured_weight: 100, effective_weight: 100,
    summary: "", checked_count: 20, failed_count: 4,
    issues: [
      issue("missing:1", "Missing values in note", "note", 3, true),
      issue("missing:2", "Missing values in email", "email", 1, true),
    ],
  }, {
    dimension: "validity", status: "evaluated", score: 75, configured_weight: 0, effective_weight: 0,
    summary: "", checked_count: 4, failed_count: 1, issues: [issue("validity:v", "Invalid email", "email", 1)],
  }],
  approved_config: {
    blueprint_id: "bp", selected_sheet: null, filename: "orders.csv", file_sha256: "abc", warnings: [],
    reference_utc: "2026-12-12", scoring_version: "1.0.1",
    rules: { accuracy_rules: [], consistency_rules: [], validity_checks: [] },
    questionnaire: { business_domain: "Other", business_purpose: "test", primary_key_column: null,
      date_column: null, freshness: "historical", critical_rules_notes: null },
    weights: { completeness: 100, uniqueness: 0, consistency: 0, accuracy: 0, validity: 0, timeliness: 0 },
  },
};

const cleaned: QualityReportResponse = {
  ...original, overall_score: 90, health_status: "Excellent", run_id: "cleaned",
  approved_config: {
    ...original.approved_config!,
    cleaning: {
      source_run_id: "source", original_score: 80, original_rows: 5, original_columns: 4,
      remaining_rows: 4, remaining_columns: 4, filename: "orders_cleaned.csv", retained_rows_sha256: "hash",
      changes: [{ id: "missing:2", label: "Missing values in email", action: "remove_rows",
        rows_removed: 1, column_removed: null }],
      skipped_checks: [],
    },
  },
};

function Panel({ source = original }: { source?: QualityReportResponse }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<QualityReportResponse | null>(null);
  return <CleaningPanel original={source} cleaned={result} rowCount={5} columnCount={4}
    busy={busy} onBusy={setBusy} onCleaned={setResult} />;
}

describe("Dashboard cleaning shortcuts", () => {
  const props = {
    dataset: {
      dataset_id: "ds", filename: "orders.csv", sheet_name: null, row_count: 5, col_count: 4,
      overall_null_percentage: 20, columns: [], preview_rows: [],
    },
    original, cleaned: null, busy: false, onBusy: vi.fn(), onCleaned: vi.fn(),
    onBackToBlueprint: vi.fn(), onAnalyzeNew: vi.fn(),
  };

  it("filters diagnostic findings separately from fix selection and shows readable counts", async () => {
    const user = userEvent.setup();
    const report = { ...original, column_diagnostics: [
      { name: "note", inferred_type: "text", null_percentage: 60, unique_percentage: 50,
        issue_count: 2, issues: ["3 missing value(s) (60%)", "1 duplicate primary key occurrence(s) in 'note'"] },
      { name: "total", inferred_type: "numeric", null_percentage: 0, unique_percentage: 100, issue_count: 0, issues: [] },
    ] };
    render(<DashboardStep {...props} original={report} />);
    await user.click(screen.getByRole("checkbox", { name: /only columns with issues/ }));
    expect(screen.queryByRole("rowheader", { name: "total" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "View details for note" }));
    expect(screen.getByText("3 missing values (60%)")).toBeVisible();
    expect(screen.getByText("1 duplicate primary key occurrence in 'note'")).toBeVisible();
    await user.type(screen.getByRole("searchbox"), "total");
    expect(screen.getByText(/No columns match/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Clear search" }));
    expect(screen.getByRole("rowheader", { name: "total" })).toBeVisible();
    expect(screen.getByText("0 of 3 fixes selected")).toBeVisible();
  });

  it("takes the user to the checklist and then the change summary on a cleaned score", async () => {
    const user = userEvent.setup();
    const { rerender } = render(<DashboardStep {...props} />);
    const review = screen.getByRole("button", { name: "Review fixes" });
    expect(review.parentElement).toHaveTextContent("3 findings across 2 dimensions.");
    const target = document.getElementById(review.getAttribute("aria-controls")!)!;
    target.scrollIntoView = vi.fn();
    await user.click(review);
    expect(target).toHaveFocus();
    expect(target.scrollIntoView).toHaveBeenCalledWith({ block: "start" });
    expect(target).toHaveTextContent("Clean a copy");
    expect(target.closest("section")).toContainElement(screen.getByRole("button", { name: "Select all fixes" }));

    rerender(<DashboardStep {...props} cleaned={cleaned} />);
    expect(screen.queryByRole("button", { name: /Review fixes/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", {name:/Changes & download/})).not.toBeInTheDocument();
    expect(screen.getByRole("heading",{name:"Quality dashboard"})).toHaveFocus();
    expect(screen.getByRole("region",{name:"Quality assessment"})).toHaveTextContent("Original score 80.00");
    expect(screen.getByRole("region",{name:"Quality assessment"})).toHaveTextContent("90.00");
    expect(screen.getByRole("heading",{name:"What changed"}).closest("section")).toContainElement(
      screen.getByRole("button", { name: "Download cleaned dataset" }));
  });

  it("offers a way to rescore instead of a broken shortcut when settings are missing", () => {
    render(<DashboardStep {...props} original={{ ...original, approved_config: null }} />);
    expect(screen.queryByRole("button", { name: /Review fixes/ })).not.toBeInTheDocument();
    expect(screen.getByText(/Score the original file again/)).toBeVisible();
    expect(screen.getByRole("button", { name: /Adjust blueprint/ })).toBeEnabled();
  });
});

describe("Cleaning a scored copy", () => {
  it("starts unselected, sends only selected fixes, compares scores and downloads the corresponding copy", async () => {
    const user = userEvent.setup();
    vi.mocked(cleanDataset).mockResolvedValueOnce(cleaned);
    vi.mocked(downloadCleaned).mockResolvedValueOnce(undefined);
    render(<Panel />);
    const apply = screen.getByRole("button", { name: "Clean and re-score" });
    expect(apply).toBeDisabled();
    await user.click(screen.getByRole("checkbox", { name: /Missing values in email/ }));
    await user.click(apply);
    expect(cleanDataset).toHaveBeenCalledWith(original, [{ id: "missing:2", action: "remove_rows" }]);
    expect(screen.getByRole("status")).toHaveTextContent("Original score 80.00. Cleaned score 90.00.");
    expect(screen.getByRole("status")).toHaveTextContent("Kept 4 of 5 rows");
    await user.click(screen.getByRole("button", { name: /Download cleaned dataset/ }));
    expect(downloadCleaned).toHaveBeenCalledWith(cleaned, "orders_cleaned.csv");
    await user.click(screen.getByRole("button", { name: "Change fixes" }));
    expect(screen.getByRole("checkbox", { name: /Missing values in email/ })).toBeChecked();
    expect(screen.queryByText(/Download cleaned dataset/)).not.toBeInTheDocument();
  });

  it("uses column removal for sparse fields and lets users select all, clear and retry", async () => {
    const user = userEvent.setup();
    vi.mocked(cleanDataset).mockRejectedValueOnce(new Error("No rows would remain."));
    render(<Panel />);
    expect(screen.getByLabelText(/Action for Missing values in note/)).toHaveValue("remove_column");
    await user.click(screen.getByText("Select all fixes"));
    expect(screen.getByText(/3 of 3 fixes selected/)).toBeVisible();
    await user.click(screen.getByText("Clean and re-score"));
    expect(cleanDataset).toHaveBeenCalledWith(original, [
      { id: "missing:1", action: "remove_column" }, { id: "missing:2", action: "remove_rows" },
      { id: "validity:v", action: "remove_rows" },
    ]);
    expect(screen.getByRole("alert")).toHaveTextContent("No rows would remain.");
    await user.click(screen.getByText("Clear selection"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("Clean and re-score")).toBeDisabled();
  });

  it("avoids removing rows for a column being dropped", async () => {
    const user = userEvent.setup();
    render(<Panel />);
    await user.selectOptions(screen.getByLabelText(/Action for Missing values in email/), "remove_column");
    await user.click(screen.getByText("Select all fixes"));
    expect(screen.getByRole("checkbox", { name: /Invalid email/ })).toBeDisabled();
    expect(screen.getByText("Covered by column removal")).toBeVisible();
    expect(screen.getByText(/2 of 2 fixes selected/)).toBeVisible();
    await user.selectOptions(screen.getByLabelText(/Action for Missing values in email/), "remove_rows");
    expect(screen.getByRole("checkbox", { name: /Invalid email/ })).toBeEnabled();
  });

  it("prevents double submission and keeps the saved score on download errors", async () => {
    const user = userEvent.setup();
    let finish!: (value: QualityReportResponse) => void;
    vi.mocked(cleanDataset).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    vi.mocked(downloadCleaned).mockRejectedValueOnce(new Error("Source unavailable"));
    render(<Panel />);
    await user.click(screen.getByRole("checkbox", { name: /Missing values in email/ }));
    await user.click(screen.getByText("Clean and re-score"));
    expect(screen.getByRole("button",{name:/Cleaning and scoring/})).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: /Missing values in email/ })).toBeDisabled();
    finish(cleaned);
    await user.click(await screen.findByText("Download cleaned dataset"));
    expect(screen.getByRole("alert")).toHaveTextContent("Source unavailable");
    expect(screen.getByText("Download cleaned dataset")).toBeEnabled();
  });

  it("distinguishes a legacy score with failures from a clean dataset", () => {
    const source = { ...original, dimensions: original.dimensions.map(d => ({
      ...d, issues: d.issues.map(({ message, column }) => ({ message, column })),
    })) };
    render(<Panel source={source} />);
    expect(screen.getByText(/No automatic fixes/)).toBeVisible();
    expect(screen.queryByText(/No cleaning needed/)).not.toBeInTheDocument();
    expect(screen.queryByText("Clean and re-score")).not.toBeInTheDocument();
  });

  it("explains how to enable cleaning when a saved configuration is unavailable", () => {
    render(<Panel source={{ ...original, approved_config: null }} />);
    expect(screen.getByText(/Score the original file again/)).toBeVisible();
    expect(screen.queryByText("Clean and re-score")).not.toBeInTheDocument();
  });

  it("offers no empty operation on a clean dataset", () => {
    render(<Panel source={{ ...original, dimensions: original.dimensions.map(d => ({ ...d, failed_count: 0, score: 100, issues: [] })) }} />);
    expect(screen.getByText(/No cleaning needed/)).toBeVisible();
    expect(screen.queryByText("Clean and re-score")).not.toBeInTheDocument();
  });
});
