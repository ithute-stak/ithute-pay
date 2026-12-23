import { expect, test } from "@playwright/test";

test("Documentation playground limits requests to scoped reads and clears results", async ({ page }) => {
  const merchant = "11111111-1111-4111-8111-111111111111";
  const application = "22222222-2222-4222-8222-222222222222";
  const id = "33333333-3333-4333-8333-333333333333";
  const calls: string[] = [];
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/api/v1/**", async route => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    if (path.endsWith("/public/card-integration")) return route.fulfill({ json: { environment: "test" } });
    if (path.endsWith("/merchants")) return route.fulfill({ json: [
      { merchant_id: merchant, merchant_name: "Demo", role: "developer", custody_mode: "own_shortcode" }
    ] });
    if (path.endsWith("/applications")) return route.fulfill({ json: [
      { id: application, name: "Fixtures", environment: "test", status: "active" },
      { id, name: "Live", environment: "live", status: "active" },
      { id, name: "Bound", environment: "test", status: "active", lending_binding: {} }
    ] });
    if (!path.endsWith("/card-playground")) return route.fulfill({ json: [] });
    expect(req.method()).toBe("GET");
    expect(req.headers().authorization).toBeUndefined();
    expect(req.headers()["x-ipay-playground"]).toBe("1");
    expect(url.searchParams.get("merchant")).toBe(merchant);
    expect(url.searchParams.get("application")).toBe(application);
    calls.push(url.searchParams.get("operation") || "");
    if (calls.length === 1) return route.fulfill({ json: [{ id }] });
    expect(url.searchParams.get("customer")).toBe(id);
    return route.fulfill({ status: 403, json: { detail: "hidden diagnostic" } });
  });
  await page.goto("/documentation#playground");
  const box = page.locator("#playground");
  const send = box.getByRole("button", { name: "Send request" });
  await send.click();
  await expect(box.locator("pre")).toContainText("environment");
  await box.getByLabel("Operation").selectOption("customers");
  await expect(send).toBeDisabled();
  await box.getByText("Load my merchants").click();
  await box.getByLabel("Merchant", { exact: true }).selectOption(merchant);
  await expect(box.getByLabel("Test application").locator("option")).toHaveCount(2);
  await box.getByLabel("Test application").selectOption(application);
  await send.click();
  await box.getByLabel("Inspect card status").selectOption(id);
  await expect(box.getByLabel("Test customer ID")).toHaveValue(id);
  await send.click();
  await expect(box.locator("pre")).toContainText("Check your role");
  await expect(box).not.toContainText("hidden diagnostic");
  await box.getByRole("button", { name: "Clear" }).click();
  await expect(box.locator("pre")).toHaveCount(0);
  expect(calls).toEqual(["customers", "status"]);
});

test("Business QA uses only the dedicated session and synthetic endpoint", async ({ page }) => {
  await page.route("**/api/v1/**", route => route.fulfill({ json: [] }));
  const calls: string[] = [];
  await page.route("https://cards.pay.ithute.co.ls/api/v1/business-qa**", async route => {
    const req = route.request();
    calls.push(new URL(req.url()).search);
    expect(req.method()).toBe("GET");
    expect(req.headers().authorization).toBeUndefined();
    await route.fulfill({ json: [{external_reference: "demo-01"}], headers: {
      "Access-Control-Allow-Origin": "http://localhost:3001", "Access-Control-Allow-Credentials": "true",
    } });
  });
  await page.goto("/business");
  await page.getByRole("link", { name: /Open iPay QA playground/ }).click();
  const box = page.locator("#playground");
  await expect(box.getByText("Load my merchants")).toHaveCount(0);
  await box.getByRole("button", { name: "Send request" }).click();
  await expect(box.locator("pre")).toContainText("demo-01");
  expect(calls).toEqual(["?operation=customers&limit=5"]);
});
