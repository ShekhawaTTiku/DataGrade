import { useState } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import ContextStep from "../ContextStep";
import type { ContextQuestionnaire, DatasetUploadResponse } from "../../types";

const MOCK_DATASET: DatasetUploadResponse = {
  dataset_id: "ds-1",
  filename: "orders.csv",
  sheet_name: null,
  row_count: 20,
  col_count: 4,
  overall_null_percentage: 2.5,
  columns: [
    {
      name: "order_id",
      inferred_type: "numeric",
      null_count: 0,
      null_percentage: 0,
      unique_count: 20,
      unique_percentage: 100,
      min_value: 1001,
      max_value: 1020,
    },
    {
      name: "order_date",
      inferred_type: "datetime",
      null_count: 0,
      null_percentage: 0,
      unique_count: 15,
      unique_percentage: 75,
      min_value: "2026-12-01",
      max_value: "2026-12-10",
    },
    {
      name: "amount",
      inferred_type: "numeric",
      null_count: 1,
      null_percentage: 5,
      unique_count: 18,
      unique_percentage: 95,
      min_value: 10,
      max_value: 500,
    },
  ],
  preview_rows: [],
};

function ControlledContextStep({
  initial,
  onSubmit = vi.fn(),
}: {
  initial?: Partial<ContextQuestionnaire>;
  onSubmit?: () => void;
}) {
  const [q, setQ] = useState<ContextQuestionnaire>({
    business_domain: "Financial Reporting",
    business_purpose: "",
    primary_key_column: null,
    date_column: null,
    freshness: "historical",
    critical_rules_notes: null,
    ...initial,
  });

  return (
    <ContextStep
      dataset={MOCK_DATASET}
      questionnaire={q}
      isPlanning={false}
      error={null}
      onChange={setQ}
      onBack={vi.fn()}
      onSubmit={onSubmit}
    />
  );
}

describe("ContextStep", () => {
  it("explains a whitespace-only purpose, then clears the error when corrected", async () => {
    const user = userEvent.setup();
    render(<ControlledContextStep />);
    const purpose = screen.getByLabelText("Dataset purpose");
    await user.type(purpose, "   ");
    await user.tab();
    expect(purpose).toHaveAccessibleDescription(/Spaces alone/);
    expect(purpose).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("button", { name: /Generate local blueprint/ })).toBeDisabled();
    await user.type(purpose, "Match orders");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Generate local blueprint/ })).toBeEnabled();
  });

  it("focuses the new question and resets freshness when the date is removed", async () => {
    const user = userEvent.setup();
    render(<ControlledContextStep initial={{ business_purpose: "Review dates" }} />);
    const summary = screen.getByText("Optional questions").closest("summary")!;
    summary.focus();
    await user.click(summary);
    const date = await screen.findByLabelText(/timestamp column/);
    expect(summary.nextElementSibling).toHaveFocus();
    const freshness = screen.getByLabelText(/Expected data freshness/);
    expect(freshness).toBeDisabled();
    await user.selectOptions(date, "order_date");
    expect(freshness).toHaveValue("30_days");
    await user.selectOptions(freshness, "7_days");
    expect(freshness).toHaveValue("7_days");
    await user.selectOptions(date, "");
    expect(freshness).toHaveValue("historical");
    expect(freshness).toBeDisabled();
  });

  it("shows what is required, disables generation and starts with the compulsory fields", () => {
    render(<ControlledContextStep />);

    const card = screen.getByTestId("context-card");
    expect(card).toHaveTextContent("Two required fields");

    const generateBtn = screen.getByRole("button", { name: /Generate local blueprint/i });
    expect(generateBtn).toBeDisabled();

    // Compulsory fields visible
    expect(screen.getByLabelText(/Business Domain/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Dataset Purpose/i)).toBeInTheDocument();

    // Optional fields hidden until explicitly opened
    expect(screen.queryByLabelText(/Primary Key/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Date \/ Timestamp Column/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Expected Data Freshness/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Critical Columns/i)).not.toBeInTheDocument();
  });

  it("confirms readiness, enables generation and keeps the required questions visible while editing the optional group", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(<ControlledContextStep onSubmit={onSubmit} />);

    const purposeInput = screen.getByLabelText(/Dataset Purpose/i);
    await user.type(purposeInput, "Monthly revenue audit");

    const card = screen.getByTestId("context-card");
    expect(card).toHaveTextContent("Required fields complete");

    const generateBtn = screen.getByRole("button", { name: /Generate local blueprint/i });
    expect(generateBtn).toBeEnabled();

    await user.click(screen.getByText("Optional questions"));
    const pkSelect = await screen.findByLabelText(/Primary Key/i);
    expect(pkSelect).toHaveValue("");
    expect(purposeInput).toBeVisible();
    expect(screen.getByLabelText(/Date \/ Timestamp Column/i)).toBeVisible();
    expect(screen.getByLabelText(/Expected Data Freshness/i)).toBeDisabled();
    expect(screen.getByLabelText(/Critical Columns/i)).toBeVisible();
    await user.selectOptions(pkSelect, "order_id");
    await user.click(screen.getByText("Optional questions"));
    expect(screen.getByText("Optional questions").closest("details")).not.toHaveAttribute("open");
    await user.click(screen.getByText("Optional questions"));
    expect(await screen.findByLabelText(/Primary Key/i)).toHaveValue("order_id");

    await user.click(generateBtn);
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it("resets readiness and disables generation when compulsory purpose is cleared", async () => {
    const user = userEvent.setup();
    render(<ControlledContextStep initial={{ business_purpose: "Initial purpose" }} />);

    const card = screen.getByTestId("context-card");
    expect(card).toHaveTextContent("Required fields complete");

    const purposeInput = screen.getByLabelText(/Dataset Purpose/i);
    await user.clear(purposeInput);

    expect(card).toHaveTextContent("Two required fields");
    expect(screen.getByRole("button", { name: /Generate local blueprint/i })).toBeDisabled();
  });

  it("closes the optional questions when the required purpose is cleared externally", async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <ContextStep
        dataset={MOCK_DATASET}
        questionnaire={{
          business_domain: "Financial Reporting",
          business_purpose: "Valid purpose",
          primary_key_column: null,
          date_column: null,
          freshness: "historical",
          critical_rules_notes: null,
        }}
        isPlanning={false}
        error={null}
        onChange={vi.fn()}
        onBack={vi.fn()}
        onSubmit={vi.fn()}
      />
    );

    await user.click(screen.getByText("Optional questions"));
    expect(await screen.findByLabelText(/Primary Key/i)).toBeVisible();

    rerender(
      <ContextStep
        dataset={MOCK_DATASET}
        questionnaire={{
          business_domain: "Financial Reporting",
          business_purpose: "",
          primary_key_column: null,
          date_column: null,
          freshness: "historical",
          critical_rules_notes: null,
        }}
        isPlanning={false}
        error={null}
        onChange={vi.fn()}
        onBack={vi.fn()}
        onSubmit={vi.fn()}
      />
    );

    expect(screen.getByLabelText(/Dataset Purpose/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Primary Key/i)).not.toBeInTheDocument();
    expect(screen.getByTestId("context-card")).toHaveTextContent("Two required fields");
    const generateBtn = screen.getByRole("button", { name: /Generate local blueprint/i });
    expect(generateBtn).toBeDisabled();
  });

  it("shows optional Specify Business Domain field when Other is selected, remains ready if left blank, and clears it on preset switch", async () => {
    const user = userEvent.setup();
    let latestState: ContextQuestionnaire | null = null;
    function Harness() {
      const [q, setQ] = useState<ContextQuestionnaire>({
        business_domain: "Financial Reporting",
        business_purpose: "",
        primary_key_column: null,
        date_column: null,
        freshness: "historical",
        critical_rules_notes: null,
      });
      latestState = q;
      return (
        <ContextStep
          dataset={MOCK_DATASET}
          questionnaire={q}
          isPlanning={false}
          error={null}
          onChange={setQ}
          onBack={vi.fn()}
          onSubmit={vi.fn()}
        />
      );
    }

    render(<Harness />);
    expect(screen.queryByLabelText(/Specify Business Domain/i)).not.toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText(/Business Domain/i), "Other");
    const customInput = screen.getByLabelText(/Specify Business Domain/i);
    expect(customInput).toBeInTheDocument();

    // Fill only Dataset Purpose while leaving Other specification blank -> optional, so Generate activates
    await user.type(screen.getByLabelText(/Dataset Purpose/i), "Ticket SLA quality");
    expect(screen.getByTestId("context-card")).toHaveTextContent("Required fields complete");
    expect(screen.getByRole("button", { name: /Generate local blueprint/i })).toBeEnabled();

    // User can type anything into Specify Business Domain
    await user.type(customInput, "Healthcare Claims");
    expect(latestState).toMatchObject({
      business_domain: "Other",
      custom_business_domain: "Healthcare Claims",
    });

    // Switching back to a preset domain hides the field and resets custom_business_domain to null
    await user.selectOptions(screen.getByLabelText(/1\. Business Domain/i), "Sales / CRM");
    expect(screen.queryByLabelText(/Specify Business Domain/i)).not.toBeInTheDocument();
    expect(latestState).toMatchObject({
      business_domain: "Sales / CRM",
      custom_business_domain: null,
    });
  });
});
