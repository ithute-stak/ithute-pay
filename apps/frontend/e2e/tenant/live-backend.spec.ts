import { expect, test, type Page } from "@playwright/test";

const backend = "http://localhost:8001";
const password = "BrowserIntegrationOnly-123!";

test.afterEach(async ({ page }) => {
  // Tenant UI issues concurrent read requests. Do not let a teardown dispose
  // an in-flight proxied APIResponse before its route is fulfilled.
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

async function liveApiProxy(page: Page) {
  // The frontend uses /api/v1 at the same origin in deployed nginx.
  // CI has no nginx: forward requests directly to the running FastAPI service.
  await page.route("**/api/v1/**", async route => {
    const request = route.request();
    const original = new URL(request.url());
    const response = await route.fetch({
      url: backend + original.pathname + original.search,
      timeout: 15000,
    });
    await route.fulfill({ response });
  });
}

async function login(page: Page, email: string) {
  const result = await page.request.post(backend + "/api/v1/auth/login", {
    data: { email, password },
  });
  expect(result.status()).toBe(200);
}

test("real FastAPI and PostgreSQL: switching tenants enforces roles and protected foreign tenant", async ({ page }) => {
  await login(page, "integration-owner@example.com");
  await liveApiProxy(page);
  const memberships = await page.request.get(backend + "/api/v1/tenant-portal/merchants");
  expect(memberships.status()).toBe(200);
  const merchants = await memberships.json();
  expect(merchants).toHaveLength(2);
  const alpha = merchants.find((entry: { role: string }) => entry.role === "owner");
  const beta = merchants.find((entry: { role: string }) => entry.role === "viewer");
  expect(alpha).toBeTruthy();
  expect(beta).toBeTruthy();

  await page.goto("/business");
  await expect(page.getByRole("heading", { name: "Business merchant portal" })).toBeVisible();
  await expect(page.getByText("Alpha Integration Merchant", { exact: true }).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "iVeri card payment drafts" })).toBeVisible();
  await expect(page.getByText("No card drafts yet.")).toBeVisible();
  await expect(page.getByRole("heading", { name: "iVeri settlement reconciliation" })).toBeVisible();
  await expect(page.getByText("No settlement cases found.")).toBeVisible();
  const settlements = await page.request.get(backend + `/api/v1/tenant-portal/merchants/${alpha.merchant_id}/iveri/settlement-cases`);
  expect(settlements.status()).toBe(200);
  expect(await settlements.json()).toEqual({posting_enabled:false,settlement_verified:false,truncated:false,cases:[]});
  await expect(page.getByText("Reconciliation alert inbox")).toBeVisible();
  await expect(page.getByText("Save alert preferences")).toBeVisible();
  await page.getByLabel("Your approved business").selectOption(beta.merchant_id);
  await expect(page.getByText("Merchant: integration-beta")).toBeVisible();
  const deniedSettlements = await page.request.get(backend + `/api/v1/tenant-portal/merchants/${beta.merchant_id}/iveri/settlement-cases`);
  expect(deniedSettlements.status()).toBe(403);
  await expect(page.getByText("Save alert preferences")).toHaveCount(0);
  await expect(page.getByText("Request one retry")).toHaveCount(0);

  // A third approved merchant without membership must remain invisible.
  const all = await page.request.get(backend + "/api/v1/tenant-portal/merchants");
  expect((await all.json()).length).toBe(2);
  const ownOverview = await page.request.get(
    backend + `/api/v1/tenant-portal/merchants/${alpha.merchant_id}/overview`
  );
  expect(ownOverview.status()).toBe(200);
  expect((await ownOverview.json()).payments_enabled_by_tenant_portal).toBe(false);
});

test("real FastAPI and PostgreSQL: viewer has no tenant configuration write access", async ({ page }) => {
  await login(page, "integration-viewer@example.com");
  await liveApiProxy(page);
  await page.goto("/business");
  await expect(page.getByText("Beta Integration Merchant", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("Reconciliation alert inbox")).toBeVisible();
  await expect(page.getByText("Save alert preferences")).toHaveCount(0);

  const memberships = await page.request.get(backend + "/api/v1/tenant-portal/merchants");
  const entries = await memberships.json();
  expect(entries).toHaveLength(1);
  const merchantId = entries[0].merchant_id;
  const csrf = (await page.context().cookies()).find(cookie => cookie.name === "ipb_csrf")?.value ?? "";
  const denied = await page.request.put(
    backend + `/api/v1/tenant-portal/merchants/${merchantId}/reconciliation/alerts/settings`,
    {
      headers: { "X-CSRF-Token": csrf },
      data: { overdue_after_days: 10, unassigned_after_days: 2 },
    },
  );
  expect(denied.status()).toBe(403);
});


test("real FastAPI and PostgreSQL: a committed synthetic payment survives lost response and browser retry", async ({ page }) => {
  test.setTimeout(90000);
  const merchant = "00000000-0000-4000-8000-000000000111";
  const application = "00000000-0000-4000-8000-000000000222";
  const path = `/api/v1/admin/iveri/merchants/${merchant}/applications/${application}/synthetic-invoices`;
  const storageKey = `ithutepay:synthetic-invoice-retry:${merchant}:${application}`;
  const responses: Array<{ reference: string; amount_minor: number; invoice_id: string; payment_id: string }> = [];
  await login(page, "integration-invoice-admin@example.com");

  // Only the response is lost. Forward the original POST to the real local
  // FastAPI service, wait for its committed success, then abort delivery to
  // Chromium. Never send a request to an external provider or production.
  await page.route("**/api/v1/**", async route => {
    const request = route.request();
    const original = new URL(request.url());
    const response = await route.fetch({
      url: backend + original.pathname + original.search,
      timeout: 15000,
    });
    if (request.method() === "POST" && original.pathname.startsWith(path + "/") && original.pathname.endsWith("/payments")) {
      expect(response.status()).toBe(200);
      const data = request.postDataJSON();
      const result = await response.json();
      expect(result).toMatchObject({
        simulated_total_minor: 10000, simulated_paid_minor: 4000,
        simulated_outstanding_minor: 6000, billable_minor: 0,
        recognized_revenue_minor: 0, invoice_issued: false,
        posting_enabled: false, execution_authorized: false,
      });
      expect(result.synthetic_payment_id).toBeTruthy();
      responses.push({
        reference: data.reference, amount_minor: data.amount_minor,
        invoice_id: result.id, payment_id: result.synthetic_payment_id,
      });
      if (responses.length === 1) {
        await response.dispose();
        return route.abort("failed");
      }
    }
    await route.fulfill({ response });
  });

  async function selectScope() {
    await expect(page.getByRole("heading", { name: "iVeri billing administration" })).toBeVisible();
    await page.getByLabel("Merchant ID", { exact: true }).fill(merchant);
    await page.getByLabel("Internal test application ID", { exact: true }).fill(application);
    await page.getByRole("button", { name: "Invoice rehearsal", exact: true }).click();
  }
  async function invoices() {
    const result = await page.request.get(backend + path);
    expect(result.status()).toBe(200);
    return result.json();
  }
  expect(await invoices()).toEqual([]);
  await page.goto("/dashboard/providers/iveri/billing");
  await selectScope();
  await page.getByLabel("Amount (LSL)", { exact: true }).fill("100.00");
  await page.getByRole("button", { name: "Create synthetic invoice", exact: true }).click();
  await expect(page.getByText("Simulated open", { exact: true })).toBeVisible();
  const initial = await invoices();
  expect(initial).toHaveLength(1);
  const invoice = initial[0];
  expect(invoice).toMatchObject({ simulated_total_minor: 10000, simulated_paid_minor: 0, billable_minor: 0 });

  const operation = page.getByRole("combobox", { name: "Operation", exact: true });
  const amount = page.getByLabel("Amount (LSL)", { exact: true });
  const retry = page.getByRole("button", { name: "Retry same request", exact: true });
  await operation.selectOption(invoice.id);
  await amount.fill("40.00");
  await page.getByRole("button", { name: "Simulate payment", exact: true }).click();
  await expect(retry).toBeEnabled();
  expect(responses).toHaveLength(1);
  expect(responses[0]).toMatchObject({ invoice_id: invoice.id, amount_minor: 4000 });
  expect(responses[0].reference).toMatch(/^[0-9a-f-]{36}$/);
  // Confirm the payment is already committed before the client retries.
  expect(await invoices()).toEqual([expect.objectContaining({
    id: invoice.id, simulated_paid_minor: 4000, simulated_outstanding_minor: 6000,
  })]);

  const pending = await page.evaluate(key => sessionStorage.getItem(key), storageKey);
  expect(JSON.parse(pending!)).toEqual({
    id: invoice.id, minor: 4000, reference: responses[0].reference,
  });
  await page.reload();
  await selectScope();
  await expect(retry).toBeEnabled();
  await expect(amount).toHaveValue("40.00");
  await expect(amount).toBeDisabled();
  await expect(operation).toBeDisabled();
  await expect(operation).toHaveValue(invoice.id);
  await page.getByRole("button", { name: "Load synthetic invoices" }).click();
  await expect(page.getByText("Simulated partial", { exact: true })).toBeVisible();
  await expect(retry).toBeEnabled();
  await retry.click();
  await expect(page.getByText("Synthetic operation recorded. No money moved.", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Retry same request", exact: true })).toHaveCount(0);
  expect(responses).toHaveLength(2);
  expect(responses[1]).toEqual(responses[0]);
  expect(await page.evaluate(key => sessionStorage.getItem(key), storageKey)).toBeNull();

  const row = page.getByRole("row").filter({ hasText: invoice.reference });
  await expect(row.getByRole("cell")).toHaveText([invoice.reference, "M100.00", "M40.00", "M60.00", "Simulated partial"]);
  const final = await invoices();
  expect(final).toEqual([expect.objectContaining({
    id: invoice.id, simulated_total_minor: 10000, simulated_paid_minor: 4000,
    simulated_outstanding_minor: 6000, billable_minor: 0,
    recognized_revenue_minor: 0, invoice_issued: false,
    posting_enabled: false, execution_authorized: false,
  })]);
});


test("real FastAPI and PostgreSQL: company M-PESA profile drafts isolate credentials and environments", async ({ page }) => {
  test.setTimeout(90000);
  await login(page, "integration-invoice-admin@example.com");
  const csrf = (await page.context().cookies()).find(c => c.name === "ipb_csrf")?.value;
  expect(csrf).toBeTruthy();
  const headers = { "X-CSRF-Token": csrf! };
  async function post(path: string, data: object) {
    const response = await page.request.post(backend + "/api/v1" + path, { headers, data });
    expect(response.status(), path).toBe(201);
    return response.json();
  }
  await post("/admin/merchant-network/master", { merchant_id: "00000000-0000-4000-8000-000000000111" });
  const a = await post("/admin/merchants", { name: "M-PESA Profile Company A", slug: "mpesa-profile-company-a" });
  const b = await post("/admin/merchants", { name: "M-PESA Profile Company B", slug: "mpesa-profile-company-b" });
  for (const merchant of [a, b]) {
    await post("/admin/merchant-network/tenants", { merchant_id: merchant.id, custody_mode: "own_shortcode" });
  }
  const aa = await post("/admin/applications", { merchant_id: a.id, name: "Company A sandbox", environment: "test" });
  const al = await post("/admin/applications", { merchant_id: a.id, name: "Company A production", environment: "live" });
  const ba = await post("/admin/applications", { merchant_id: b.id, name: "Company B sandbox", environment: "test" });
  await liveApiProxy(page);
  await page.goto("/dashboard/merchant-network/mpesa");
  await expect(page.getByRole("heading", { name: "Company M-PESA profiles" })).toBeVisible();
  const company = page.getByRole("combobox", { name: "Company", exact: true });
  const app = page.getByRole("combobox", { name: "Company application", exact: true });
  await company.selectOption(a.id);
  await app.selectOption(aa.id);
  await page.getByLabel("Company business shortcode").fill("765431");
  await page.getByLabel("Registered Origin").fill("https://company-a.example");
  await page.getByLabel(/Company API key/).fill("synthetic-company-a-key");
  await page.getByLabel(/Company public key/).fill("synthetic-company-a-public");
  await page.getByLabel("B2B merchant transfers").check();
  await page.getByRole("button", { name: "Save disabled profile draft" }).click();
  await expect(page.getByText("Company profile draft saved. Financial execution remains disabled.")).toBeVisible();
  await expect(page.getByLabel(/Company API key/)).toHaveValue("");
  await expect(page.getByLabel(/Company API key/)).toHaveAttribute("placeholder", "Leave blank to retain");
  const saved = await page.request.get(backend + `/api/v1/admin/merchant-network/tenants/${a.id}/mpesa-profiles/${aa.id}`);
  expect(saved.status()).toBe(200);
  expect(await saved.json()).toMatchObject({ status: "draft", has_api_key: true, live_execution_authorized: false, requested_capabilities: ["transfer"] });
  expect(await saved.text()).not.toContain("synthetic-company-a-key");
  // Preview uses the company shortcode, not the master credentials, and
  // terminates without creating a transfer or any financial posting.
  await page.getByLabel("Proposed amount (LSL)").fill("15.00");
  await page.getByRole("button", { name: "Preview direct B2B route" }).click();
  await expect(page.getByText("Shortcode: 765431", { exact: true })).toBeVisible();
  await expect(page.getByText("Company profile is not active", { exact: true })).toBeVisible();
  await expect(page.getByText(/Financial execution disabled\. Separate provider certification/)).toBeVisible();
  await page.getByLabel("Transfer purpose").selectOption("funding_transfer");
  await page.getByLabel("Transfer direction").selectOption("master_to_company");
  await page.getByRole("button", { name: "Preview direct B2B route" }).click();
  await expect(page.getByText("Shortcode: 765431", { exact: true })).toBeVisible();
  // Unsaved credential input must be discarded when changing scopes.
  await page.getByLabel(/Company API key/).fill("unsaved-must-not-cross-company");
  await company.selectOption(b.id);
  await app.selectOption(ba.id);
  await expect(page.getByLabel(/Company API key/)).toHaveValue("");
  await expect(page.getByLabel("Company business shortcode")).toHaveValue("");
  await company.selectOption(a.id);
  await page.getByRole("button", { name: "Production", exact: true }).click();
  await app.selectOption(al.id);
  await expect(page.getByLabel(/Company API key/)).toHaveValue("");
  await expect(page.getByLabel("Company business shortcode")).toHaveValue("");
});
