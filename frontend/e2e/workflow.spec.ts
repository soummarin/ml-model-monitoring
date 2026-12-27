import { expect, test, type Page } from "@playwright/test";
import { production, rows, save, scorers } from "./fixtures";

const email = process.env.E2E_EMAIL ?? "admin@example.com";
const password = process.env.E2E_PASSWORD ?? "local-admin-password";
const name = `e2e-${Date.now()}`;
const hour = 3600_000;

test("the complete monitoring workflow, through the interface", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));

  await page.goto("/");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();

  await test.step("1. register a model", async () => {
    await page.getByRole("link", { name: "Model registry" }).click();
    await page.getByRole("button", { name: "Register model" }).click();
    await page.getByLabel("Name").fill(name);
    await page.getByLabel("Positive class").fill("yes");
    await page.getByRole("button", { name: "Register", exact: true }).click();
    await expect(page.getByRole("heading", { name })).toBeVisible();
  });

  await test.step("2. upload a reference dataset, after a malformed one is refused", async () => {
    await page.getByRole("button", { name: "Upload reference data" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Name").fill("reference");
    await dialog.getByLabel("Target column").fill("actual");
    await dialog.getByLabel("CSV file").setInputFiles({
      name: "bad.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("a,b\n1,2\n3\n"),
    });
    await dialog.getByRole("button", { name: "Upload file" }).click();
    await expect(dialog.getByRole("alert")).toContainText("Line 3 has 1 values");
    const reference = rows(800, 1).map((r) => ({
      ...r,
      prediction: scorers["1.0.0"](r.income, r.plan) > 0 ? "yes" : "no",
    }));
    await dialog.getByLabel("CSV file").setInputFiles(save("reference.csv", reference));
    await dialog.getByRole("button", { name: "Upload file" }).click();
    await expect(page.getByRole("table", { name: "Datasets" })).toContainText("800");
  });

  for (const v of ["1.0.0", "2.0.0"]) {
    await page.getByRole("button", { name: "Add version" }).click();
    const d = page.getByRole("dialog");
    await d.getByLabel("Version", { exact: true }).fill(v);
    await d.getByLabel("Algorithm").fill("Rule");
    await d.getByLabel("Model type").fill("linear");
    await d.getByRole("button", { name: "Save version" }).click();
    await expect(page.getByRole("heading", { name: v })).toBeVisible();
  }

  const start = new Date(Date.now() - 2 * hour);
  const shifted = rows(400, 2, 1.5);

  await test.step("3. upload production data for both versions", async () => {
    await page.getByRole("link", { name: "Datasets" }).click();
    for (const v of ["1.0.0", "2.0.0"] as const) {
      await page.getByRole("button", { name: "Upload production data" }).click();
      const d = page.getByRole("dialog");
      await d.getByLabel("Model version").selectOption({ label: `${name} ${v}` });
      await d.getByLabel("Name").fill(`production ${v}`);
      const file = save(`prod-${v}.csv`, production(v, shifted, "p", start));
      await d.getByLabel("CSV file").setInputFiles(file);
      await d.getByRole("button", { name: "Upload file" }).click();
      await expect(d.getByRole("status")).toContainText("400 predictions stored");
      await d.getByRole("button", { name: "Done" }).click();
    }
  });

  const version = (p: Page) => p.getByLabel("Model version", { exact: true });
  await test.step("4 to 6. run monitoring, detect the drift, inspect the feature", async () => {
    await page.getByRole("link", { name: "Data drift" }).click();
    await version(page).selectOption({ label: `${name} 1.0.0` });
    await expect(page.getByText("No monitoring runs yet")).toBeVisible();
    await runMonitoring(page);
    await expect(page.getByText("1 of 3 evaluated features drifted")).toBeVisible();
    await expect(page.getByRole("heading", { name: "income" })).toBeVisible();
    await expect(page.getByText("Kolmogorov-Smirnov").first()).toBeVisible();
    await page.getByRole("button", { name: "age", exact: true }).click();
    await expect(page.getByRole("heading", { name: "age" })).toBeVisible();
  });

  await test.step("7. performance needs labels, then appears", async () => {
    await page.getByRole("link", { name: "Performance", exact: true }).click();
    await expect(page.getByText("Labels are not available for this period")).toBeVisible();
    await page.getByRole("link", { name: "Datasets" }).click();
    const labels = shifted.map((r, i) => ({ prediction_id: `p${i}`, actual: r.actual }));
    const file = save("labels.csv", labels);
    for (const v of ["1.0.0", "2.0.0"]) {
      await page.getByRole("button", { name: "Upload labels" }).click();
      const d = page.getByRole("dialog");
      await d.getByLabel("Model version").selectOption({ label: `${name} ${v}` });
      await d.getByLabel("CSV file").setInputFiles(file);
      await d.getByRole("button", { name: "Upload file" }).click();
      await expect(d.getByRole("status")).toContainText("400 predictions labeled");
      await d.getByRole("button", { name: "Done" }).click();
    }
    await page.getByRole("link", { name: "Performance", exact: true }).click();
    await version(page).selectOption({ label: `${name} 1.0.0` });
    const scores = page.getByRole("table", { name: "Scores", exact: true });
    await expect(scores).toBeVisible();
    await expect(scores.getByRole("row", { name: /^F1/ })).toContainText(/0\.\d{3}/);
    await expect(page.getByRole("table", { name: "Confusion matrix" })).toBeVisible();
  });

  await test.step("8. run again with labels and create a report", async () => {
    await page.getByRole("link", { name: "Data drift" }).click();
    await runMonitoring(page);
    await expect(page.getByText(/F1 is .* worse/)).toBeVisible();
    await page.getByRole("button", { name: "Create report" }).click();
    await expect(page.getByRole("heading", { name: "Reports", exact: true })).toBeVisible();
    const report = page.getByRole("article");
    await expect(report).toContainText(name);
    await expect(report).toContainText("income");
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download Markdown" }).click();
    expect((await download).suggestedFilename()).toContain(name);
  });

  await test.step("9. acknowledge the alert it raised", async () => {
    await page.getByRole("link", { name: "Alerts" }).click();
    await page
      .getByRole("table", { name: "Alerts" })
      .getByRole("row", { name: new RegExp(`Performance degradation.*${name}`) })
      .getByRole("button")
      .click();
    // Wait for the clicked alert's panel, not the one that was open before.
    await expect(page.getByRole("definition").filter({ hasText: name })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Performance degradation" })).toBeVisible();
    await page.getByLabel("Note").fill("Checking the income feed");
    await page.getByRole("button", { name: "Acknowledge" }).click();
    await expect(page.getByText(`Acknowledged by ${email}`)).toBeVisible();
    await expect(page.getByText("Checking the income feed")).toBeVisible();
  });

  await test.step("10. compare the two versions", async () => {
    await page.getByRole("link", { name: "Compare versions" }).click();
    await page.getByLabel("Model", { exact: true }).selectOption({ label: name });
    await expect(page.getByText(/Across 400 requests scored by both/)).toBeVisible();
    const latency = page.getByRole("row", { name: /Median latency/ });
    await expect(latency).toContainText("−2");
  });

  expect(errors).toEqual([]);
});

async function runMonitoring(page: Page) {
  await page.getByRole("button", { name: "Run monitoring" }).click();
  const queued = page.waitForResponse(
    (r) => r.url().endsWith("/runs") && r.request().method() === "POST",
  );
  await page.getByRole("dialog").getByRole("button", { name: "Start run" }).click();
  expect((await queued).status()).toBe(202);
  await expect(page.getByRole("dialog")).toBeHidden();
  // The worker is a separate process; the page polls until it finishes.
  await expect(page.getByText(/monitoring run is in progress/)).toBeHidden({ timeout: 60_000 });
  await expect(page.getByRole("heading", { name: "Findings" })).toBeVisible();
}
