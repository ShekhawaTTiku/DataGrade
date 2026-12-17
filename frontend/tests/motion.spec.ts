import { expect, test } from "@playwright/test";
import { attachRuntimeMonitors } from "../e2e/helpers";

test("motion is registered, interruptible and limited to data arrivals", async ({ page }) => {
  const monitor = attachRuntimeMonitors(page);
  await page.emulateMedia({reducedMotion:"no-preference"});
  await page.addInitScript(() => {
    const seen = new Set<string>();
    const errors = new Set<string>();
    const arrivals = new Set<Animation>();
    Object.assign(window, { motionReport: () => ({ seen: [...seen], errors: [...errors], runs: arrivals.size }) });
    function inspect() {
      for (const anim of document.getAnimations()) {
        const effect = anim.effect as KeyframeEffect;
        const el = effect?.target;
        const id = el?.closest("[data-motion]")?.getAttribute("data-motion") ?? "";
        if (!/^m([1-9]|10|11)$/.test(id)) errors.add("Outside registry " + el?.outerHTML.slice(0,80));
        if (effect.getTiming().iterations === Infinity && id !== "m10") errors.add("Loop " + id);
        if (el?.classList.contains("earned")) arrivals.add(anim);
        seen.add(id);
      }
      requestAnimationFrame(inspect);
    }
    requestAnimationFrame(inspect);
  });
  const report = () => page.evaluate(() => (window as any).motionReport());
  const button = (name: string | RegExp) => page.getByRole("button", {name, exact:typeof name === "string"});
  await page.goto("/");
  await expect.poll(async () => (await report()).seen).toContain("m1");
  await page.locator('[data-cell=B4]').hover();
  await expect(page.locator(".scan-caption")).toContainText("missing a customer email");
  await expect.poll(() => page.locator(".scan-box rect").evaluate(el => getComputedStyle(el).opacity)).toBe("0");
  await page.locator(".dropzone").dispatchEvent("dragenter");
  await expect(button(/Release here/)).toBeVisible();
  await expect.poll(async () => (await report()).seen).toContain("m2");
  await page.locator(".dropzone").dispatchEvent("dragleave");
  await button("Help").click();
  await expect(button("Close help")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(button("Help")).toBeFocused();
  let release!: () => void;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/upload", async route => { await delayed; await route.continue(); }, {times:1});
  // Click the title end of the sample row, well outside the text link.
  await page.locator(".samples tbody tr").first().click({position:{x:50,y:30}});
  try {
    await expect.poll(async () => (await report()).seen).toContain("m10");
    await expect(page.locator(".incoming")).toContainText("sales_orders.csv");
    await expect(page.locator(".incoming")).toContainText("SHA-256");
  } finally { release(); }
  await expect(page.getByRole("heading",{name:"Dataset profile"})).toBeFocused();
  await expect.poll(async () => (await report()).seen).toContain("m3");
  await button(/Continue to context/).click();
  await page.locator("#ctx-domain").selectOption("Sales / CRM");
  await page.locator("#ctx-purpose").fill("Check order tracking");
  await page.locator(".optional summary").focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".optional .disclosure-body")).toBeFocused();
  await page.locator("#ctx-pk").selectOption("order_id");
  await button(/Generate local/).click();
  await button("Run quality checks").click();
  await expect(page.locator(".score-value b")).toHaveText("96.89");
  await expect.poll(async () => (await report()).runs).toBe(1);
  await button("Completeness").focus();
  await expect(page.locator(".point-segment[data-linked]")).toHaveAttribute("data-evidence","completeness");
  await button(/Adjust blueprint/).click();
  await button(/Step 4/).click();
  await expect(page.locator(".score-value b")).toHaveText("96.89");
  await button("Review fixes").click();
  await expect(page.locator("#cleaning")).toBeFocused();
  await expect(page.locator(".fix-list input:checked")).toHaveCount(0);
  await button("Select all fixes").click();
  await expect.poll(async () => (await report()).seen).toContain("m6");
  await button("Clean and re-score").click();
  await expect(page.locator(".score-value b")).toHaveText("100.00");
  await expect(page.locator(".original-score")).toContainText("96.89");
  await expect.poll(() => page.evaluate(() => document.getAnimations().length)).toBe(0);
  const result = await report();
  expect(result.errors).toEqual([]);
  expect(result.runs).toBe(1);
  // M8 is the direct evidence selection checked above, with no animation.
  expect(result.seen.sort()).toEqual(["m1","m2","m3","m4","m5","m6","m7","m9","m10","m11"].sort());
  monitor.assertClean();
});
