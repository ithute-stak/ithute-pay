import { expect, test, type Page } from "@playwright/test";

/** Mock only the tenant API. No credentials, external provider or money movement. */
async function mockPortal(page: Page, role: "owner" | "viewer" = "owner") {
  const visited: string[] = [];
  await page.route("**/api/v1/tenant-portal/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    visited.push(path);
    const match = path.match(/\/merchants\/(tenant-a|tenant-b)\//);
    const merchant = match?.[1] ?? "tenant-a";
    const payload = ((): unknown => {
      if (path.endsWith("/tenant-portal/merchants")) return [
        { merchant_id: "tenant-a", merchant_name: "Alpha Merchant", role, custody_mode: "own_shortcode" },
        { merchant_id: "tenant-b", merchant_name: "Beta Merchant", role: "viewer", custody_mode: "own_shortcode" },
      ];
      if (path.endsWith("/overview")) return {
        merchant: { id: merchant, name: merchant === "tenant-a" ? "Alpha Merchant" : "Beta Merchant", slug: merchant },
        contract: { status: "approved", kyc_status: "verified", custody_mode: "own_shortcode" },
        shortcodes: [],
        agreement: null,
        payments_enabled_by_tenant_portal: false,
      };
      if (path.endsWith("/applications")) return [];
      if (path.endsWith("/reports/summary")) return {
        start: "2026-10-28", end: "2026-11-03", timezone: "UTC",
        transaction_totals: [], reconciliation_status_counts: [],
        settlement_totals: [], disclaimer: "Recorded figures are not provider balances.",
      };
      if (path.endsWith("/transactions")) return [];
      if (path.endsWith("/reconciliation/items")) return [];
      if (path.endsWith("/reconciliation/operations")) return {
        generated_at: "2026-11-03T10:00:00Z", overdue_after_days: 7,
        total_cases: 0, open_cases: 0, closed_cases: 0,
        overdue_cases: 0, unassigned_cases: 0, escalated_cases: 0,
        status_counts: {}, classification_counts: {},
        ageing_buckets: { "0-2": 0, "3-7": 0, "8-14": 0, "15-30": 0, "31+": 0 },
        workloads: [], overdue: [], overdue_display_limit: 100,
        disclaimer: "Operational case ages only.",
      };
      if (path.endsWith("/reconciliation/alerts/settings")) return {
        overdue_after_days: 7, unassigned_after_days: 2,
        overdue_enabled: true, unassigned_enabled: true, escalated_enabled: true,
      };
      if (path.endsWith("/reconciliation/alerts/delivery-status")) return {
        delivery_enabled: false, channel: "ithute_push", scope: "current_user",
        statuses: {}, delivery_note: "Worker is not scheduled.",
      };
      if (path.endsWith("/reconciliation/alerts/deliveries")) return {
        delivery_enabled: false, scope: "tenant", counts: {},
        items: [], limit: 100, delivery_note: "Worker is not scheduled.",
      };
      if (path.endsWith("/reconciliation/alerts")) return {
        unacknowledged_count: 0, alerts: [], display_limit: 200,
        delivery: "in_app_on_demand", disclaimer: "No automatic payments.",
      };
      if (path.endsWith("/reconciliation/exceptions")) return [];
      return null;
    })();
    if (payload === null) {
      await route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ detail: "Unknown mock route" }) });
      return;
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(payload) });
  });
  return visited;
}

test("iPay branding uses the new wordmark and payment icon", async ({ page }) => {
  await page.goto("/login");
  await expect(page).toHaveTitle("iPay");
  await expect(page.getByRole("heading", { name: "Sign in to iPay" })).toBeVisible();
  const wordmark = page.getByRole("img", { name: "iPay", exact: true });
  await expect(wordmark).toBeVisible();
  await expect.poll(() => wordmark.evaluate((image: HTMLImageElement) => image.complete && image.naturalWidth > 0)).toBe(true);
  const icon = await page.request.get("/brand/ipay-icon.svg");
  expect(icon.ok()).toBeTruthy();
  const iconSource = await icon.text();
  expect(iconSource).toContain('aria-label="iPay"');
  expect(iconSource).toContain("money transfers");
  const horizontal = await page.request.get("/brand/ipay-wordmark.svg");
  expect(horizontal.ok()).toBeTruthy();
  expect(await horizontal.text()).toContain("Payments · Transfers · Collections");
  await expect(page.locator("body")).not.toContainText(/\bIthutePay\b|\bIthute Pay\b|Pay Bridge/i);
  await mockPortal(page);
  await page.goto("/business");
  await expect(page.getByRole("img", { name: "iPay", exact: true })).toBeVisible();
});

test("tenant switching uses merchant-scoped endpoints and keeps live money movement disabled", async ({ page }) => {
  const requests = await mockPortal(page);
  await page.goto("/business");
  await expect(page.getByRole("heading", { name: "Business merchant portal" })).toBeVisible();
  await expect(page.getByText("Alpha Merchant", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("Investigation operations")).toBeVisible();
  await expect(page.getByText("Reconciliation alert inbox")).toBeVisible();
  await expect(page.getByText("Push delivery monitoring")).toBeVisible();
  await page.getByLabel("Your approved business").selectOption("tenant-b");
  await expect(page.getByText("Beta Merchant", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("Merchant: tenant-b")).toBeVisible();
  await expect.poll(() => requests.some(path => path.includes("/merchants/tenant-b/reconciliation/alerts/deliveries"))).toBe(true);
  await expect(page.getByText("Request one retry")).toHaveCount(0);
  await expect(page.getByText("Save alert preferences")).toHaveCount(0);
});

test("viewer cannot edit alert settings or request retries", async ({ page }) => {
  await mockPortal(page, "viewer");
  await page.goto("/business");
  await expect(page.getByText("Reconciliation alert inbox")).toBeVisible();
  await expect(page.getByText("Save alert preferences")).toHaveCount(0);
  await expect(page.getByText("Request one retry")).toHaveCount(0);
  await expect(page.getByText("Push delivery monitoring")).toBeVisible();
});

test("M-PESA company schedule monitor isolates application scope and remains read-only", async ({page}) => {
  const calls:string[]=[];
  const first="00000000-0000-4000-8000-000000000001";
  const second="00000000-0000-4000-8000-000000000002";
  const loan="00000000-0000-4000-8000-000000000003";
  const cursor="00000000-0000-4000-8000-000000000004";
  const reportFlags={scheduled_job_created:false,provider_certified:false,mandate_verified:false,
    balance_verified:false,retry_authorized:false,idempotency_reserved:false,dispatch_enabled:false,
    posting_enabled:false,execution_authorized:false};
  await mockPortal(page);
  await page.route("**/api/v1/tenant-portal/merchants/*/applications", route=>route.fulfill({json:[
      {id:"a1",name:"Active test",environment:"test",status:"active"},
      {id:"a2",name:"Production",environment:"live",status:"active"},
      {id:"a3",name:"Inactive test",environment:"test",status:"inactive"}]}));
  await page.route(/\/api\/v1\/tenant-portal\/merchants\/[^/]+\/applications\/[^/]+\/mpesa\/collection-schedule\?/,async route=>{
    const url=new URL(route.request().url());
    const path=url.pathname;
    if(path.endsWith("/mpesa/collection-schedule")){
      calls.push(route.request().method()+" "+path+"?"+url.searchParams.toString());
      const horizon=Number(url.searchParams.get("horizon_days"));
      const next=url.searchParams.has("after");
      const items=next?[]:[
        {mandate_id:first,loan_reference:loan,due_on:"2026-12-08",scheduled_on:"2026-12-08",
          estimated_minor:40000,outcome:"due_today",next_action:"refresh_and_preview_on_due_date",retry_authorized:false},
        {mandate_id:second,due_on:"2026-12-08",scheduled_on:null,estimated_minor:0,
          outcome:"reconcile_original",next_action:"manual_reconciliation",retry_authorized:false}];
      return route.fulfill({json:{source:"offline_company_collection_schedule",as_of:"2026-12-08",currency:"LSL",
        horizon_days:horizon,scanned_count:items.length,next_cursor:next?null:cursor,items,
        due_today_count:next?0:1,future_count:0,manual_reconciliation_count:next?0:1,...reportFlags}});
    }
    return route.fallback();
  });
  await page.goto("/business");
  const select=page.getByLabel("Collection test application");
  await expect(select.locator("option")).toHaveText(["Select active test application","Active test"]);
  await select.selectOption("a1");
  const monitor=page.getByRole("region",{name:"M-PESA collection monitor",exact:true});
  await expect(monitor.getByText("Live execution disabled",{exact:true})).toBeVisible();
  await expect(monitor.getByText(loan,{exact:true})).toBeVisible();
  await monitor.getByRole("button",{name:"Review needed",exact:true}).click();
  await expect(monitor.getByText("Previous charge — reconcile first",{exact:true})).toBeVisible();
  await expect(monitor.getByText(loan,{exact:true})).toHaveCount(0);
  await expect(monitor.getByText("Reconcile manually; do not retry",{exact:true})).toBeVisible();
  await monitor.getByRole("button",{name:"Next page",exact:true}).click();
  await expect(monitor.getByText("No collections in this view.",{exact:true})).toBeVisible();
  await monitor.getByRole("button",{name:"First page",exact:true}).click();
  await expect(monitor.getByText(loan,{exact:true})).toBeVisible();
  await monitor.getByLabel("Collection horizon").selectOption("14");
  await expect.poll(()=>calls.some(c=>c.includes("horizon_days=14"))).toBe(true);
  await page.getByLabel("Your approved business").selectOption("tenant-b");
  await expect(monitor).toHaveCount(0);
  expect(calls.every(c=>c.startsWith("GET /api/v1/tenant-portal/merchants/tenant-a/applications/a1/mpesa/collection-schedule"))).toBe(true);
});

test("M-PESA mandate workspace registers and cancels synthetic records only", async ({page})=>{
  const loan="00000000-0000-4000-8000-000000000003";
  const id="00000000-0000-4000-8000-000000000005";
  const date="2026-12-08";
  const flags={dispatch_enabled:false,execution_authorized:false};
  const record={mandate_id:id,loan_reference:loan,status:"offline_fixture",frequency:"once",
    starts_on:date,expires_on:date,day_from:null,day_to:null,maximum_minor:50000,total_limit_minor:75000,
    partial_amount_allowed:false,source:"offline_mandate_fixture",currency:"LSL",
    provider_certified:false,mandate_verified:false,posting_enabled:false,...flags};
  let rows:typeof record[]=[];
  const writes:string[]=[];
  await mockPortal(page);
  await page.route("**/api/v1/tenant-portal/merchants/*/applications",route=>route.fulfill({json:[
    {id:"a1",name:"Active test",environment:"test",status:"active"}]}));
  await page.route("**/api/v1/tenant-portal/merchants/tenant-a/applications/a1/mpesa/mandate-fixtures**",async route=>{
    const req=route.request(), path=new URL(req.url()).pathname;
    if(req.method()==="GET"&&path.endsWith("/snapshot/"+loan)){
      return route.fulfill({json:{loan_reference:loan,version:1,as_of:date,due_on:date,outstanding_minor:75000,
        installment_remaining_minor:50000,currency:"LSL",source:"authenticated_test_application_assertion",
        current_business_date:true,debt_verified:false,consent_verified:false,...flags}});
    }
    if(req.method()==="POST"&&path.endsWith("/mandate-fixtures")){
      expect(req.postDataJSON()).toEqual({loan_reference:loan,expected_snapshot_version:1,
        maximum_minor:50000,total_limit_minor:75000,partial_amount_allowed:false,frequency:"once",
        starts_on:date,expires_on:date,day_from:null,day_to:null,confirm_synthetic_only:true});
      writes.push("register");rows=[record];return route.fulfill({json:record});
    }
    if(req.method()==="POST"&&path.endsWith("/"+id+"/revoke")){
      writes.push("cancel");rows=[{...record,status:"offline_revoked"}];return route.fulfill({json:rows[0]});
    }
    if(req.method()==="GET"&&path.endsWith("/mandate-fixtures")){
      return route.fulfill({json:{items:rows,next_cursor:null,can_manage:true,source:"offline_mandate_workspace",...flags}});
    }
    return route.fulfill({status:404,json:{}});
  });
  await page.goto("/business");
  await page.getByLabel("Collection test application").selectOption("a1");
  await page.getByRole("tab",{name:"Mandates",exact:true}).click();
  const workspace=page.getByRole("region",{name:"M-PESA mandate workspace"});
  await expect(workspace.getByText("Live execution disabled",{exact:true})).toBeVisible();
  await workspace.getByRole("button",{name:"Register test mandate",exact:true}).click();
  await workspace.getByLabel("Synthetic loan reference (UUID)").fill(loan);
  await workspace.getByRole("button",{name:"Load lender snapshot"}).click();
  await expect(workspace.getByText("Test snapshot version 1",{exact:false})).toBeVisible();
  const save=workspace.getByRole("button",{name:"Save synthetic mandate"});
  await expect(save).toBeDisabled();
  await workspace.getByLabel("I confirm this is synthetic test data only", {exact:false}).check();
  await save.click();
  await expect(workspace.getByText(loan,{exact:true})).toBeVisible();
  await workspace.getByRole("button",{name:"Cancel test mandate",exact:true}).click();
  expect(writes).toEqual(["register"]);
  await workspace.getByRole("button",{name:"Confirm cancellation"}).click();
  await expect(workspace.getByText("Test mandate cancelled.",{exact:false})).toBeVisible();
  await expect(workspace.getByRole("button",{name:"Cancel test mandate",exact:true})).toHaveCount(0);
  expect(writes).toEqual(["register","cancel"]);
  await page.getByLabel("Your approved business").selectOption("tenant-b");
  await expect(workspace).toHaveCount(0);
});

test("M-PESA readiness distinguishes local flags from provider authorization", async ({page})=>{
  const calls:string[]=[];
  let submissions=0;
  await mockPortal(page);
  await page.route("**/api/v1/tenant-portal/merchants/*/applications",route=>route.fulfill({json:[
    {id:"a1",name:"Active test",environment:"test",status:"active"},
    {id:"a2",name:"Production",environment:"live",status:"active"},
    {id:"a3",name:"Inactive test",environment:"test",status:"inactive"}]}));
  await page.route("**/api/v1/tenant-portal/merchants/tenant-a/applications/*/mpesa/authorization-readiness",async route=>{
    const request=route.request(), path=new URL(request.url()).pathname;
    calls.push(request.method()+" "+path);
    const sandbox=path.includes("/a1/");
    return route.fulfill({json:{
      source:"offline_mpesa_authorization_readiness",merchant_id:"tenant-a",application_id:sandbox?"a1":"a2",
      environment:sandbox?"sandbox":"production",profile_status:sandbox?"application_profile":"not_configured",
      inherited_profile_present:false,
      credentials:{api_key_present:sandbox,public_key_present:sandbox,origin_present:sandbox},
      checks:{application_profile:sandbox,credential_fields_present:sandbox,shortcode_ownership_matches:sandbox,
        company_and_master_accounts_ready:sandbox,profile_configuration_checks_passed:sandbox,direct_debit_locally_configured:sandbox},
      capabilities:["collection","reversal","query","payout","transfer","authorization","direct_debit"].map(product=>({
        product,requested:product==="direct_debit",locally_configured:sandbox&&product==="direct_debit",provider_authorized:false})),
      certification_summary:{as_of:"2026-12-09",profile_bound:sandbox,
        provider_authorized:false,execution_authorized:false,dispatch_enabled:false,
        products:["collection","reversal","query","payout","transfer","authorization","direct_debit"].map(product=>({
          product,categories:["credentials","product_permission","certification_result","operational_restrictions"].map(category=>({
            category,current:0,pending:sandbox&&product==="direct_debit"&&category==="product_permission"?submissions:0,stale:0,adverse:0
          }))
        }))},
      local_rehearsal_ready:sandbox,credential_connectivity_verified:false,provider_authorized:false,
      customer_consent_verified:false,execution_authorized:false,dispatch_enabled:false,
      activation_requirements:["provider_confirmed_application_credentials","provider_confirmed_products_and_direct_debit_terms",
        "provider_test_and_certification_evidence","customer_consent_and_mandate_verification",
        "approved_operational_controls_and_separate_release"]
    }});
  });
  await page.goto("/business");
  await page.getByRole("tab",{name:"Provider readiness",exact:true}).click();
  const select=page.getByLabel("Readiness application");
  await expect(select.locator("option")).toHaveText(["Select active application","Active test (Sandbox)","Production (Production)"]);
  await select.selectOption("a1");
  const panel=page.getByRole("region",{name:"M-PESA provider readiness"});
  await expect(panel.getByText("Local checks passed",{exact:true})).toBeVisible();
  await expect(panel.getByText("Not verified",{exact:true})).toBeVisible();
  await expect(panel.getByRole("row").filter({hasText:"Direct debit"})).toContainText("Pending");
  await expect(panel.getByText("Live execution disabled",{exact:true})).toBeVisible();
  await expect(panel.getByRole("row").filter({hasText:"Direct debit"})).toContainText("Missing current review");
  const evidenceId="00000000-0000-4000-8000-000000000123";
  const safety={provider_authorized:false,execution_authorized:false,dispatch_enabled:false};
  const item={id:evidenceId,product:"direct_debit",category:"product_permission",provider_reference:"VOD-CASE-123",
    restrictions_reference:null,issued_on:"2026-01-01",expires_on:null,submitted_at:"2026-01-01T12:00:00Z",
    revision:0,status:"submitted",expired:false,profile_changed:false,current_local_review:false,history:[],...safety};
  await page.route("**/api/v1/tenant-portal/merchants/tenant-a/applications/a1/mpesa/certification-evidence", async route=>{
    if(route.request().method()==="POST"){
      const data=route.request().postDataJSON();
      expect(data).toMatchObject({expected_profile_revision:"a".repeat(64),product:"direct_debit",category:"product_permission",
        provider_reference:"VOD-CASE-123",issued_on:"2026-01-01",confirm_reference_only:true});
      expect(data.request_key).toMatch(/^[0-9a-f-]{36}$/);
      submissions++;
      return route.fulfill({json:item});
    }
    return route.fulfill({json:{source:"local_mpesa_certification_evidence",merchant_id:"tenant-a",application_id:"a1",
      environment:"sandbox",profile_revision:"a".repeat(64),items:submissions?[item]:[],next_cursor:null,
      can_submit:true,can_review:false,...safety}});
  });
  await panel.getByRole("button",{name:"Certification evidence",exact:true}).click();
  await expect(panel.getByText("No certification evidence on this page.")).toBeVisible();
  const submit=panel.getByRole("button",{name:"Submit for local review"});
  await expect(submit).toBeDisabled();
  await panel.getByLabel("Provider case / document reference").fill("VOD-CASE-123");
  await panel.getByLabel("Issued on").fill("2026-01-01");
  await panel.getByLabel("I am submitting a non-sensitive reference only",{exact:false}).check();
  await submit.click();
  await expect(panel.getByText("VOD-CASE-123",{exact:true})).toBeVisible();
  await expect(panel.getByText("Awaiting local review",{exact:true})).toBeVisible();
  await expect(panel.getByRole("button",{name:"Record local review"})).toHaveCount(0);
  expect(submissions).toBe(1);
  await panel.getByRole("button",{name:"Readiness checklist",exact:true}).click();
  await expect(panel.getByRole("row").filter({hasText:"Direct debit"})).toContainText("1 pending");
  await select.selectOption("a2");
  await expect(panel.getByText("Not configured",{exact:true})).toBeVisible();
  await expect(panel.getByText("Sandbox only",{exact:true})).toBeVisible();
  await expect(panel.getByRole("row").filter({hasText:"Direct debit"})).not.toContainText("1 pending");
  await expect(panel.getByText("Local checks passed",{exact:true})).toHaveCount(0);
  await page.getByLabel("Your approved business").selectOption("tenant-b");
  await expect(panel).toHaveCount(0);
  expect(calls.every(c=>c.startsWith("GET /api/v1/tenant-portal/merchants/tenant-a/"))).toBe(true);
});

test("lending dashboard isolates company history and selects the requested key scope", async ({page}) => {
  await mockPortal(page);
  const base = "**/api/v1/tenant-portal/merchants/tenant-a/applications";
  await page.route(base, route=>route.fulfill({json:[{id:"a1",name:"Integration A",environment:"test",
    status:"active",reviewed_test_access:true,lending_binding:{platform:"loanhub",external_company_id:"company-a",status:"active"}}]}));
  await page.route(base+"/a1/credentials",route=>route.fulfill({json:[]}));
  await page.route(base+"/a1/integration",route=>route.fulfill({json:{
    application_id:"a1",merchant_id:"tenant-a",platform:"loanhub",company_id:"company-a",binding_status:"active",
    reviewed:true,keys:{"payments:capabilities:read":1},checked_at:"2026-12-13T10:00:00Z",delivery_enabled:false,subscriptions:[],
    history:[{id:"evt_dashboard",type:"prepared",status:"retrying",attempts:1,http_status:503,
      created_at:"2026-12-13T09:00:00Z",next_attempt:"2026-12-13T09:01:00Z"}],
  }}));
  await page.goto("/business");
  await page.locator("#credential-app").selectOption("a1");
  const panel = page.locator("section").filter({has:page.locator("#credential-app")}).last();
  await expect(panel.getByText("company-a",{exact:true})).toBeVisible();
  await panel.getByText("Verify your company with the SDK").click();
  await expect(panel.locator("pre")).toContainText('external_company_id="company-a"');
  await panel.getByRole("button",{name:"TypeScript"}).click();
  await expect(panel.locator("pre")).toContainText('merchantId: "tenant-a"');
  await expect(panel.locator("pre")).toContainText('applicationId: "a1"');
  await panel.getByRole("button",{name:"0 · Manage"}).last().click();
  await expect(panel.getByLabel("Credential scope")).toHaveValue("payments:lending:mpesa:requests:test");
  await panel.getByRole("button",{name:"Webhooks",exact:true}).click();
  await expect(panel.getByText("Test delivery off")).toBeVisible();
  await panel.getByRole("button",{name:"Delivery history",exact:true}).click();
  await expect(panel.getByText("evt_dashboard")).toBeVisible();
  await panel.getByLabel("Delivery status",{exact:true}).selectOption("failed");
  await expect(panel.getByText("No matching events.")).toBeVisible();
  await panel.getByLabel("Delivery status",{exact:true}).selectOption("all");
  await expect(panel.getByText("evt_dashboard")).toBeVisible();
  await page.getByLabel("Your approved business").selectOption("tenant-b");
  await expect(page.getByText("evt_dashboard")).toHaveCount(0);
});

test("sandbox previews use minor units and clear stale results",async ({page})=>{
  await mockPortal(page);
  const base="**/api/v1/tenant-portal/merchants/tenant-a/applications";
  const identity={merchant_id:"tenant-a",application_id:"a1"};
  await page.route(base,route=>route.fulfill({json:[{id:"a1",name:"Lending",environment:"test",status:"active",
    reviewed_test_access:true,lending_binding:{platform:"loanhub",external_company_id:"company-a",status:"active"}}]}));
  await page.route(base+"/a1/credentials",route=>route.fulfill({json:[]}));
  await page.route(base+"/a1/integration",route=>route.fulfill({json:{...identity,platform:"loanhub",company_id:"company-a",
    checked_at:"2026-12-13T09:00:00Z",reviewed:true,history:[],subscriptions:[],keys:{}}}));
  const sent:Record<string,unknown>[]=[];
  await page.route(base+"/a1/integration/playground",async route=>{
    if(route.request().method()==="GET") return route.fulfill({json:{...identity,customers:["test-id"],as_of:"2026-12-13",
      loans:[{customer_id:"test-id",loan_reference:"loan-id",expected_snapshot_version:3,expected_snapshot_fingerprint:"a".repeat(64),
        outstanding_minor:75000,installment_remaining_minor:50000}]}});
    const body=route.request().postDataJSON();
    sent.push(body);
    return route.fulfill({json:{...identity,requested_minor:body.amount_minor,estimated_commission_minor:123,
      blockers:[],configuration_and_reference_checks_passed:true,execution_authorized:false,persisted:false,money_moved:false}});
  });
  await page.goto("/business");
  await page.locator("#credential-app").selectOption("a1");
  await page.getByRole("button",{name:"Playground",exact:true}).click();
  const form=page.locator("form").filter({hasText:"M-PESA sandbox"});
  await form.getByLabel("Scenario").selectOption("partial_repayment");
  await form.getByLabel("Amount (LSL)").fill("123.45");
  const run=form.getByRole("button",{name:"Run preview"});
  await expect(run).toBeDisabled();
  await form.getByRole("checkbox").check();
  await run.click();
  await expect(page.getByText("Local checks passed",{exact:true})).toBeVisible();
  expect(sent).toHaveLength(1);
  expect(sent[0]).toMatchObject({purpose:"partial_repayment",amount_minor:12345,expected_snapshot_version:3,
    customer_id:"test-id",loan_reference:"loan-id",confirm_synthetic_only:true});
  await page.getByText("Run this preview with the SDK").click();
  const sample=page.locator("details").filter({hasText:"Run this preview with the SDK"});
  await expect(sample.locator("pre")).toContainText("preview_lending_mpesa_checkout");
  await sample.getByRole("button",{name:"TypeScript"}).click();
  await expect(sample.locator("pre")).toContainText("previewLendingMpesaCheckout");
  await expect(sample.locator("pre")).toContainText('"amount_minor": 12345');
  await expect(sample.locator("pre")).not.toContainText("ipb_test_");
  await form.getByLabel("Amount (LSL)").fill("12.345");
  await expect(sample).toHaveCount(0);
  await expect(page.getByText("Local checks passed",{exact:true})).toHaveCount(0);
  await run.click();
  await expect(form.getByRole("alert")).toContainText("two decimal places");
  expect(sent).toHaveLength(1);
});

test("public LoanHub guide changes synthetic examples without submitting payments", async ({page})=>{
  const sent:string[]=[];
  await page.route("**/api/v1/payments/**", route=>{
    sent.push(route.request().url());
    return route.abort();
  });
  await page.setViewportSize({width:390,height:844});
  await page.goto("/documentation#lending");
  const guide=page.getByRole("region",{name:"LoanHub integration guide"});
  await guide.getByRole("button",{name:"Check authentication",exact:false}).click();
  await expect(guide).toContainText("verify_lending_company");
  await guide.getByRole("button",{name:"Request examples"}).click();
  const body=async()=>JSON.parse(await guide.locator("pre").first().innerText());
  expect(await body()).toMatchObject({purpose:"new_loan",confirm_synthetic_only:true,amount_minor:50000});
  await guide.getByLabel("Operation",{exact:true}).selectOption("save");
  await expect(guide).toContainText("/requests/disbursement");
  await expect(guide).toContainText("Idempotency-Key");
  await guide.getByLabel("Loan scenario").selectOption({label:"Early settlement"});
  await expect(guide).toContainText("/checkout-preview");
  expect(await body()).toMatchObject({purpose:"early_settlement",amount_minor:75000,settlement_quote_amount_minor:75000});
  await guide.getByLabel("Loan scenario").selectOption({label:"Partial repayment"});
  expect(await body()).not.toHaveProperty("settlement_quote_amount_minor");
  await guide.getByRole("button",{name:"Errors & recovery"}).click();
  await guide.getByText("409 · Conflict").click();
  await expect(guide.getByText(/Recover the original reference/)).toBeVisible();
  await guide.getByRole("button",{name:"Webhooks",exact:true}).click();
  await expect(guide).toContainText("X-IPB-Signature");
  await expect(guide).toContainText("/webhook-preview");
  expect(sent).toEqual([]);
});

test("iPay password sign-in is the only staff login and QA uses local customer credentials", async ({page}) => {
  await page.goto("/login");
  await expect(page.getByLabel("Email address")).toBeVisible();
  await expect(page.getByLabel("Password", {exact:true})).toBeVisible();
  await expect(page.getByRole("button", {name:"Sign in",exact:true})).toBeVisible();
  await expect(page.locator("body")).not.toContainText(/!thute Auth|Continue with !thute|migration sign-in/);
  await page.goto("/business/qa");
  await expect(page.getByText(/dedicated iPay QA email and password/)).toBeVisible();
  await expect(page.getByRole("link", {name:/Open QA sign-in/})).toHaveAttribute("href","https://cards.pay.ithute.co.ls/cards");
});
