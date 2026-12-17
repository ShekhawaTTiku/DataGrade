import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { attachRuntimeMonitors } from "../e2e/helpers";

function python(script: string, ...paths: string[]) {
  const windows = process.platform === "win32";
  return execFileSync(windows ? "py" : "python3.11", [
    ...(windows ? ["-3.11"] : []), "-c", script, ...paths
  ], { encoding: "utf8" });
}

test("downloads the exact retained records in both source formats", async ({page}, info) => {
  const monitor = attachRuntimeMonitors(page);
  const csv = "src/sales_orders.csv";
  const workbook = info.outputPath("review.xlsx");
  python(`
import csv, sys, openpyxl
w = openpyxl.Workbook()
w.active.title = "Stock"
w.active.append(["sku","count"])
w.active.append(["A",2])
w.create_sheet("Empty")
s = w.create_sheet("Orders")
with open(sys.argv[1], encoding="utf-8-sig", newline="") as f:
    for row in csv.reader(f): s.append(row)
w.save(sys.argv[2])
`, csv, workbook);

  const saved: string[] = [];
  const button = (name: RegExp) => page.getByRole("button", {name});
  for (const source of [csv, workbook]) {
    const original = readFileSync(source);
    await page.setViewportSize(source === csv ? {width: 1440, height: 900} : {width: 390, height: 844});
    await page.goto("/");
    const browse = button(/Browse files/);
    await expect(browse).toBeInViewport({ratio: 1});
    const [picker] = await Promise.all([page.waitForEvent("filechooser"), browse.click()]);
    await picker.setFiles(source);
    if (source === workbook) {
      await expect(page.getByRole("radio",{name:/^Empty/})).toBeDisabled();
      const orders = page.getByRole("radio",{name:/^Orders/});
      await orders.click();
      // A worksheet is selected once the server has loaded its profile.
      await expect(orders).toBeChecked();
      await expect(page.locator(".file-context")).toContainText("Orders");
    }
    await button(/Continue to context/).click();
    await page.locator("#ctx-domain").selectOption("Sales / CRM");
    await page.locator("#ctx-purpose").fill("Check order tracking");
    await page.locator(".optional summary").click();
    await page.locator("#ctx-pk").selectOption("order_id");
    await button(/Generate local/).click();
    const scoring = page.waitForResponse(response => response.url().endsWith("/score"));
    await button(/Run quality checks/).click();
    const report = await (await scoring).json();
    await expect(page.locator(".numeral")).toHaveText("96.89");
    await button(/Select all fixes/).click();
    await button(/Clean and re-score/).click();
    await expect(page.locator(".numeral")).toHaveText("100.00");
    await button(/Review changes/).click();
    await expect(page.getByRole("heading",{name:"What changed"})).toBeFocused();
    const [download] = await Promise.all([
      page.waitForEvent("download"), button(/Download cleaned dataset/).click()
    ]);
    expect(download.suggestedFilename()).toBe(source === csv ? "sales_orders_cleaned.csv" : "review_cleaned.xlsx");
    const file = info.outputPath(download.suggestedFilename());
    await download.saveAs(file);
    saved.push(file);
    expect(readFileSync(source).equals(original)).toBe(true);
    const unchanged = await page.request.get("/api/datasets/" + report.dataset_id + "/runs/" + report.run_id);
    expect(await unchanged.json()).toEqual(report);
  }
  // The second 1010 and six other rows fail at least one approved check.
  const result = python(`
import csv, sys, openpyxl
def rows(path):
    with open(path, encoding="utf-8-sig", newline="") as f: return list(csv.reader(f))
source = rows(sys.argv[1])
expected = [r for i,r in enumerate(source) if i not in (11,12,13,14,15,18,20)]
assert len(expected) == 14 and len(expected[0]) == 7
assert rows(sys.argv[2]) == expected
book = openpyxl.load_workbook(sys.argv[3], read_only=True)
assert book.sheetnames == ["Orders"]
assert [list(row) for row in book.active.values] == expected
book.close()
print("verified")
`, csv, ...saved);
  expect(result.trim()).toBe("verified");
  monitor.assertClean();
});
