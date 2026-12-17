import { expect, test } from "@playwright/test";
import { assertNoHorizontalOverflow, attachRuntimeMonitors, hasWorkbook, DATA_SAMPLE_XLSX } from "./helpers";

test.describe("Suite B — Three operational sheets with optional live planning", () => {
  test.skip(!hasWorkbook, "Private workbook is available only on the internship machine.");
  test("Power Connection: blueprint, accordion rules, scoring, and re-score", async ({ page }) => {
    const monitor = attachRuntimeMonitors(page);
    await page.goto("/");

    await page.locator('input[type="file"]').setInputFiles(DATA_SAMPLE_XLSX);
    const selector = page.getByTestId("sheet-selector");
    await expect(selector).toBeVisible();

    await selector.getByRole("radio", { name: /^Power Connection\b/ }).click();
    await expect(page.locator(".file-context").getByText("Power Connection", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: /Continue to Context Questions/i }).click();

    // Step 2: Other + Utility Operations, PK = Receipt No, Date = Application Date, Historical
    await page.getByLabel(/1\. Business Domain/i).selectOption("Other");
    await page.getByLabel(/Specify Business Domain/i).fill("Utility Operations");
    await page
      .getByLabel(/Dataset Purpose/i)
      .fill("Track power connection applications, cycle times, and SLA compliance");

    await page.locator("summary").filter({ hasText: "Optional questions" }).click();
    await page.getByLabel(/Primary Key/i).selectOption("Receipt No");
    await page.getByLabel(/Date \/ Timestamp Column/i).selectOption("Application Date");
    await page.getByLabel("Expected data freshness").selectOption("historical");
    if (process.env.DQ_LIVE === "1") await page.getByRole("radio", { name: "Plan with a cloud model" }).check();

    // DQ_LIVE=1 requires an actual cloud response, otherwise use the offline fallback.
    await page.getByRole("button", { name: /Generate (AI Scoring|Local) Blueprint/i }).click();
    await expect(page.getByText(/Scoring Blueprint Review/i)).toBeVisible({ timeout: 150_000 });
    if (process.env.DQ_LIVE === "1") {
      await expect(page.getByText(/^Planned by (Gemini|Groq)$/)).toBeVisible();
    } else {
      await expect(page.getByText(/^Planned on this computer$/i)).toBeVisible();
    }
    await expect(page.getByText(/Total\s*100\.00%/)).toBeVisible();

    // Expand the native rules disclosure
    const disclosure = page.locator("details.rules");
    await expect(disclosure).not.toHaveAttribute("open");
    await disclosure.locator("summary").click();
    await expect(disclosure).toHaveAttribute("open");

    // Run Deterministic Scoring
    await page.getByRole("button", { name: /Run quality checks/i }).click();
    await expect(page.getByText(/Overall Quality Score/i)).toBeVisible();
    await assertNoHorizontalOverflow(page, "Power Connection Dashboard");

    // Log observed live metrics for E2E report
    const heroText = await page.locator(".score-value").innerText();
    console.log("BROWSER_RESULT_POWER_CONNECTION:", JSON.stringify(heroText));

    // Adjust blueprint and re-score
    await page.getByRole("button", { name: /Adjust blueprint and re-score/i }).click();
    await expect(page.getByText(/Scoring Blueprint Review/i)).toBeVisible();
    const firstNumberInput = page.locator('input[type="number"]').first();
    await firstNumberInput.fill((await firstNumberInput.inputValue()) === "40" ? "41" : "40");
    await page.getByRole("button", { name: /Normalize weights/i }).click();
    await expect(page.getByText(/Total\s*100\.00%/)).toBeVisible();

    await page.getByRole("button", { name: /Run quality checks/i }).click();
    await expect(page.getByText(/Overall Quality Score/i)).toBeVisible();

    monitor.assertClean();
  });

  test("Water Connection: blueprint, weight normalization, scoring & \\xa0 100% null diagnostics", async ({
    page,
  }) => {
    const monitor = attachRuntimeMonitors(page);
    await page.goto("/");

    await page.locator('input[type="file"]').setInputFiles(DATA_SAMPLE_XLSX);
    const selector = page.getByTestId("sheet-selector");
    await selector.getByRole("radio", { name: /^Water Connection\b/ }).click();
    await expect(page.locator(".file-context").getByText("Water Connection", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: /Continue to Context Questions/i }).click();
    await page.getByLabel(/1\. Business Domain/i).selectOption("Other");
    await page.getByLabel(/Specify Business Domain/i).fill("Utility Water Supply");
    await page
      .getByLabel(/Dataset Purpose/i)
      .fill("Audit water connection workflow timestamps and hold remarks");

    await page.locator("summary").filter({ hasText: "Optional questions" }).click();
    await page.getByLabel(/Primary Key/i).selectOption("Application/ Reciept No");
    await page.getByLabel(/Date \/ Timestamp Column/i).selectOption("Application Reciving date");
    await page.getByLabel("Expected data freshness").selectOption("historical");
    if (process.env.DQ_LIVE === "1") await page.getByRole("radio", { name: "Plan with a cloud model" }).check();

    await page.getByRole("button", { name: /Generate (AI Scoring|Local) Blueprint/i }).click();
    await expect(page.getByText(/Scoring Blueprint Review/i)).toBeVisible({ timeout: 150_000 });
    if (process.env.DQ_LIVE === "1") {
      await expect(page.getByText(/^Planned by (Gemini|Groq)$/)).toBeVisible();
    } else {
      await expect(page.getByText(/^Planned on this computer$/i)).toBeVisible();
    }

    // Adjust & normalize weights to 100%
    const firstWeight = page.getByRole("spinbutton").first();
    await firstWeight.fill((await firstWeight.inputValue()) === "35" ? "36" : "35");
    await page.getByRole("button", { name: /Normalize weights/i }).click();
    await expect(page.getByText(/Total\s*100\.00%/)).toBeVisible();

    await page.getByRole("button", { name: /Run quality checks/i }).click();
    await expect(page.getByText(/Overall Quality Score/i)).toBeVisible();

    const heroText = await page.locator(".score-value").innerText();
    console.log("BROWSER_RESULT_WATER_CONNECTION:", JSON.stringify(heroText));

    // Confirm \xa0 remark columns show 100.00% missing in Column Health & Diagnostics
    const diagSection = page.locator("section").filter({ hasText: "Column Health & Diagnostics" }).first();
    const remarkRow = diagSection.locator("tr").filter({ hasText: "Remark (Hold after land survey)" });
    await expect(remarkRow).toContainText("100.00%");
    const holdRow = diagSection.locator("tr").filter({ hasText: "Hold at HOD signature" });
    await expect(holdRow).toContainText("100.00%");

    monitor.assertClean();
  });

  test("Observations: blueprint & scoring for Workplace Safety & HSE", async ({ page }) => {
    const monitor = attachRuntimeMonitors(page);
    await page.goto("/");

    await page.locator('input[type="file"]').setInputFiles(DATA_SAMPLE_XLSX);
    const selector = page.getByTestId("sheet-selector");
    await selector.getByRole("radio", { name: /^Observations\b/ }).click();
    await expect(page.locator(".file-context").getByText("Observations", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: /Continue to Context Questions/i }).click();
    await page.getByLabel(/1\. Business Domain/i).selectOption("Other");
    await page.getByLabel(/Specify Business Domain/i).fill("Workplace Safety & HSE");
    await page
      .getByLabel(/Dataset Purpose/i)
      .fill("Monitor safety inspection visits, risk potential, and closure actions");

    await page.locator("summary").filter({ hasText: "Optional questions" }).click();
    await page.getByLabel(/Primary Key/i).selectOption("Visit ID");
    await page.getByLabel(/Date \/ Timestamp Column/i).selectOption("Created On");
    await page.getByLabel("Expected data freshness").selectOption("historical");
    if (process.env.DQ_LIVE === "1") await page.getByRole("radio", { name: "Plan with a cloud model" }).check();

    await page.getByRole("button", { name: /Generate (AI Scoring|Local) Blueprint/i }).click();
    await expect(page.getByText(/Scoring Blueprint Review/i)).toBeVisible({ timeout: 150_000 });
    if (process.env.DQ_LIVE === "1") {
      await expect(page.getByText(/^Planned by (Gemini|Groq)$/)).toBeVisible();
    } else {
      await expect(page.getByText(/^Planned on this computer$/i)).toBeVisible();
    }

    await page.getByRole("button", { name: /Run quality checks/i }).click();
    await expect(page.getByText(/Overall Quality Score/i)).toBeVisible();
    await assertNoHorizontalOverflow(page, "Observations Dashboard");

    const heroText = await page.locator(".score-value").innerText();
    console.log("BROWSER_RESULT_OBSERVATIONS:", JSON.stringify(heroText));

    monitor.assertClean();
  });
});
