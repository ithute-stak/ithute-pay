import { expect, test } from "@playwright/test";
import { readFile } from "node:fs/promises";

test("iVeri is selectable in both provider controls without exposing payment activation", async ({page}) => {
  await page.setViewportSize({width:1440,height:1000});
  await page.route("**/api/v1/**",async route => {
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/auth/me")) return route.fulfill({json:{id:"fixture-admin",full_name:"Fixture Admin",email:"fixture@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/gateway/provider-configurations")) return route.fulfill({json:[{provider:"mpesa",environment:"production",mode:"live",enabled:true,active:true}]});
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard");
  await expect(page.getByRole("heading",{name:"Choose a payment provider"})).toBeVisible();
  await page.getByRole("button",{name:"Open iVeri"}).click();
  await expect(page.getByRole("heading",{name:"iVeri / Nedbank workspace"})).toBeVisible();
  await expect(page.getByText("Dispatch locked.",{exact:false}).first()).toBeVisible();
  await expect(page.getByLabel("Switch active payment provider")).toHaveValue("iveri");
  await expect(page.getByLabel("Switch payment provider",{exact:true})).toHaveValue("iveri");
  await expect(page.locator("nav").getByRole("link",{name:"Environment profiles",exact:true})).toBeVisible();
  await expect(page.locator("nav").getByRole("link",{name:"Payouts",exact:true})).toHaveCount(0);
  await page.getByLabel("Switch payment provider",{exact:true}).selectOption("mpesa");
  await expect(page.getByRole("heading",{name:"M-Pesa Lesotho workspace"})).toBeVisible();
  await expect(page.locator("nav").getByRole("link",{name:"Payouts",exact:true})).toBeVisible();
  await page.getByLabel("Switch active payment provider").selectOption("iveri");
  await expect(page.getByRole("heading",{name:"iVeri / Nedbank workspace"})).toBeVisible();
  await page.locator("nav").getByRole("link",{name:"Environment profiles",exact:true}).click();
  await expect(page).toHaveURL(/\/dashboard\/providers\/iveri\/environment-profiles$/);
});


test("environment profile scope choices isolate merchant and test/live applications", async ({page}) => {
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/auth/me")) return route.fulfill({json:{id:"fixture-admin",full_name:"Fixture Admin",email:"fixture@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/merchants")) return route.fulfill({json:[
      {id:"m1",name:"First merchant",status:"active"},
      {id:"m2",name:"Second merchant",status:"active"},
      {id:"m3",name:"Inactive merchant",status:"disabled"},
    ]});
    if(path.endsWith("/admin/applications")) return route.fulfill({json:[
      {id:"a1",merchant_id:"m1",name:"First test",environment:"test",status:"active"},
      {id:"a2",merchant_id:"m1",name:"First live",environment:"live",status:"active"},
      {id:"a3",merchant_id:"m1",name:"Inactive test",environment:"test",status:"disabled"},
      {id:"a4",merchant_id:"m2",name:"Second live",environment:"live",status:"active"},
    ]});
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/environment-profiles");
  const sandbox=page.getByRole("region",{name:"Sandbox configuration",exact:true});
  const production=page.getByRole("region",{name:"Production configuration",exact:true});
  await expect(sandbox).toBeVisible();
  await expect(sandbox.getByRole("combobox",{name:"Merchant",exact:true})).toBeEnabled();
  await sandbox.getByRole("combobox",{name:"Merchant",exact:true}).selectOption("m1");
  await expect(sandbox.getByLabel("Internal test application")).toBeEnabled();
  await expect(sandbox.getByLabel("Internal test application").locator("option")).toHaveText(["Choose test application","First test"]);
  await expect(sandbox.getByLabel("Merchant",{exact:true}).locator("option")).toHaveText(["Choose active merchant","First merchant","Second merchant"]);
  await sandbox.getByLabel("Internal test application").selectOption("a1");
  await expect(sandbox.getByRole("button",{name:"Load profile status"})).toBeEnabled();
  await sandbox.getByLabel("Merchant",{exact:true}).selectOption("m2");
  await expect(sandbox.getByLabel("Internal test application")).toHaveValue("");
  await expect(sandbox.getByRole("button",{name:"Load profile status"})).toBeDisabled();
  await expect(sandbox.getByRole("link",{name:"Create an internal application"})).toHaveAttribute("href","/dashboard/applications");
  await page.getByRole("tab",{name:"Production / Live",exact:true}).click();
  await expect(sandbox).toHaveCount(0);
  await production.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await expect(production.getByLabel("Internal live application").locator("option")).toHaveText(["Choose live application","First live"]);
  await expect(production.getByRole("button",{name:"Load profile status"})).toBeDisabled();
});


test("configuration tabs keep credentials, diagnostics, tests and readiness separate",async({page})=>{
  const requests:string[]=[];
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    requests.push(route.request().method()+" "+path);
    if(path.endsWith("/auth/me")) return route.fulfill({json:{id:"fixture-admin",full_name:"Fixture Admin",email:"fixture@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/merchants")) return route.fulfill({json:[{id:"m1",name:"Test merchant",status:"active"}]});
    if(path.endsWith("/admin/applications")) return route.fulfill({json:[
      {id:"a1",merchant_id:"m1",name:"Test app",environment:"test",status:"active"},
      {id:"a2",merchant_id:"m1",name:"Live app",environment:"live",status:"active"}
    ]});
    if(path.endsWith("/environment-profiles/sandbox"))return route.fulfill({json:{
      assessment_schema:1,activation_decision:"no_go",authentication_verified:false,network_verified:false,
      local_checks:Object.fromEntries(["dedicated_encryption_key","staged_profile","scope_bound_envelope","credential_format","requested_products","callback_registration","three_ds_return_registration","reporting_configuration","transaction_limit"].map(k=>[k,k==="dedicated_encryption_key"?"pass":"blocked"])),
      external_checks:Object.fromEntries(["gateway_https_transport","provider_credential_authentication","environment_assignment","currency_and_product_permissions","callback_authentication","three_ds_policy","reporting_access","acquirer_certification","production_release_approval"].map(k=>[k,"unverified"])),
      environment:"sandbox",provider_mode:"Test",gateway:"https://portal.nedsecure.co.za",version:0,state:"not_configured",configuration_valid:false,authentication:null,currency:null,products:[],reporting_configured:false,callback_configured:false,three_ds_return_configured:false,limit_configured:false,provider_certified:false,dispatch_enabled:false,posting_enabled:false,live_enabled:false
    }});
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard");
  await page.getByRole("button",{name:"Open iVeri"}).click();
  await page.locator("nav").getByRole("link",{name:"Environment profiles",exact:true}).click();
  await expect(page.locator("nav a[aria-current='page']")).toHaveCount(1);
  await expect(page.locator("nav").getByRole("link",{name:"Environment profiles",exact:true})).toHaveAttribute("aria-current","page");
  await expect(page.getByRole("tab",{name:"Sandbox / Test",exact:true})).toHaveAttribute("aria-selected","true");
  const sandbox=page.getByRole("region",{name:"Sandbox configuration",exact:true});
  await sandbox.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await sandbox.getByLabel("Internal test application").selectOption("a1");
  await sandbox.getByRole("button",{name:"Load profile status"}).click();
  await expect(sandbox.getByLabel("Certificate ID",{exact:true})).toBeVisible();
  await expect(sandbox.getByRole("button",{name:"Run synthetic suite"})).toHaveCount(0);
  await sandbox.getByLabel("Certificate ID",{exact:true}).fill("synthetic-draft");
  await sandbox.getByRole("tab",{name:"Transaction tests"}).click();
  await expect(sandbox.getByRole("button",{name:"Run synthetic suite"})).toBeVisible();
  await expect(sandbox.getByRole("button",{name:"Run approved PANToken test"})).toBeDisabled();
  await expect(sandbox.getByRole("checkbox",{name:"Retain successful test token in encrypted storage"})).toBeDisabled();
  await expect(sandbox.getByRole("button",{name:"Load retained tokens"})).toBeVisible();
  await expect(sandbox.getByRole("region",{name:"Sandbox mandate drafts"})).toBeVisible();
  await expect(sandbox.getByRole("button",{name:"Create test mandate draft"})).toBeDisabled();
  await expect(sandbox.getByRole("button",{name:"Load mandate drafts"})).toBeVisible();
  await expect(sandbox.getByText("Server gate locked",{exact:true})).toBeVisible();
  await expect(sandbox.getByRole("button",{name:"Save encrypted sandbox profile"})).toHaveCount(0);
  await sandbox.getByRole("tab",{name:"Gateway diagnostics"}).click();
  await expect(sandbox.getByRole("button",{name:"Test gateway HTTPS"})).toBeVisible();
  await expect(sandbox.getByRole("button",{name:"Rehearse sandbox authentication"})).toBeDisabled();
  await sandbox.getByRole("tab",{name:"Readiness & validation"}).click();
  await expect(sandbox.getByText("Validation and release assessment — No go")).toBeVisible();
  await sandbox.getByRole("tab",{name:"Readiness & validation"}).press("Home");
  await expect(sandbox.getByRole("tab",{name:"Credentials & settings"})).toHaveAttribute("aria-selected","true");
  await expect(sandbox.getByLabel("Certificate ID",{exact:true})).toHaveValue("synthetic-draft");
  await page.getByRole("tab",{name:"Production / Live",exact:true}).click();
  await expect(page.getByRole("tab",{name:"Transaction tests"})).toHaveCount(0);
  await expect(page.getByRole("region",{name:"Production configuration",exact:true})).toBeVisible();
  await page.getByRole("tab",{name:"Sandbox / Test",exact:true}).click();
  await expect(page.getByRole("region",{name:"Sandbox configuration",exact:true}).getByLabel("Merchant",{exact:true})).toHaveValue("");
  await expect(page.getByRole("button",{name:"Save encrypted sandbox profile"})).toHaveCount(0);
  expect(requests.filter(r=>/^(POST|PUT|PATCH|DELETE) .*\/admin\/iveri\//.test(r))).toEqual([]);
});


test("local sandbox installment controls never expose financial execution",async({page})=>{
  const mid="11111111-1111-4111-8111-111111111111";
  const tid="22222222-2222-4222-8222-222222222222";
  const iid="33333333-3333-4333-8333-333333333333";
  const day="2026-12-05";
  const flags={consent_verified:false,provider_certified:false,payment_enabled:false,dispatch_enabled:false,posting_enabled:false};
  const mandate={id:mid,token_id:tid,reference:"LOCAL-PLAN",maximum_minor:5000,currency:"LSL",frequency:"once",starts_on:day,ends_on:day,state:"sandbox_test",version:0,...flags};
  const item={id:iid,mandate_id:mid,period:"once",due_on:day,amount_minor:5000,currency:"LSL",state:"sandbox_planned",version:0,mandate_version:0,consent_verified:false,balance_verified:false,execution_authorized:false,dispatch_enabled:false,posting_enabled:false,retry_authorized:false};
  let items:typeof item[]=[];
  const requests:string[]=[];
  let malformedPreview=false;
  page.on("dialog",dialog=>dialog.accept());
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    const method=route.request().method();
    if(path.endsWith("/auth/me"))return route.fulfill({json:{id:"fixture-admin",full_name:"Fixture Admin",email:"fixture@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/merchants"))return route.fulfill({json:[{id:"m1",name:"Test merchant",status:"active"}]});
    if(path.endsWith("/admin/applications"))return route.fulfill({json:[{id:"a1",merchant_id:"m1",name:"Test app",environment:"test",status:"active"}]});
    if(path.endsWith("/environment-profiles/sandbox"))return route.fulfill({json:{
      assessment_schema:1,activation_decision:"no_go",authentication_verified:false,network_verified:false,
      local_checks:Object.fromEntries(["dedicated_encryption_key","staged_profile","scope_bound_envelope","credential_format","requested_products","callback_registration","three_ds_return_registration","reporting_configuration","transaction_limit"].map(k=>[k,"pass"])),
      external_checks:Object.fromEntries(["gateway_https_transport","provider_credential_authentication","environment_assignment","currency_and_product_permissions","callback_authentication","three_ds_policy","reporting_access","acquirer_certification","production_release_approval"].map(k=>[k,"unverified"])),
      environment:"sandbox",provider_mode:"Test",gateway:"https://portal.nedsecure.co.za",version:2,state:"staged",configuration_valid:true,authentication:"legacy",currency:"LSL",products:["recurring"],reporting_configured:true,callback_configured:true,three_ds_return_configured:true,limit_configured:true,provider_certified:false,dispatch_enabled:false,posting_enabled:false,live_enabled:false
    }});
    if(path.endsWith("/sandbox-mandates"))return route.fulfill({json:{environment:"sandbox",today:day,mandates:[mandate],consent_verified:false,payment_enabled:false}});
    if(path.endsWith("/installments")){
      if(method==="POST"){
        expect(route.request().postDataJSON()).toEqual({expected_profile_version:2,expected_mandate_version:0,amount_minor:5000,confirm_synthetic_only:true});
        requests.push("generate");items=[{...item}];
      }
      return route.fulfill({json:{environment:"sandbox",mandate_id:mid,mandate_state:"sandbox_test",today:day,installments:items,execution_authorized:false,dispatch_enabled:false,posting_enabled:false}});
    }
    if(path.endsWith("/repayment-preview")){
      expect(method).toBe("POST");
      const data=route.request().postDataJSON();
      expect(data).toEqual({expected_profile_version:2,expected_mandate_version:0,expected_version:0,
        outstanding_minor:3500,requested_minor:5000,assume_partial_permission:data.assume_partial_permission,confirm_synthetic_only:true});
      expect(typeof data.assume_partial_permission).toBe("boolean");
      requests.push("preview");
      const partial=data.assume_partial_permission===true;
      return route.fulfill({json:{...item,outcome:partial?"amount_prepared":"amount_change_requires_permission",
        source:"hypothetical_lender_amount",requested_minor:5000,outstanding_minor:3500,
        effective_limit_minor:5000,proposed_minor:partial?3500:0,hypothetical_remaining_minor:partial?0:3500,
        assumed_partial_permission:partial,debt_verified:false,partial_permission_verified:false,
        reservation_created:malformedPreview}});
    }
    if(path.endsWith("/hold")){
      expect(method).toBe("POST");
      expect(route.request().postDataJSON()).toEqual({expected_profile_version:2,expected_mandate_version:0,expected_version:0,confirm_local_hold_only:true});
      requests.push("hold");items=[{...item,state:"sandbox_held",version:1}];
      return route.fulfill({json:items[0]});
    }
    if(path.endsWith("/cancel")){
      expect(method).toBe("POST");
      expect(route.request().postDataJSON()).toEqual({expected_version:1});
      requests.push("cancel");items=[{...item,state:"sandbox_cancel",version:2}];
      return route.fulfill({json:items[0]});
    }
    if(method!=="GET"&&path.includes("/admin/iveri/"))throw new Error("Unexpected mutation "+path);
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/environment-profiles");
  const sandbox=page.getByRole("region",{name:"Sandbox configuration",exact:true});
  await sandbox.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await sandbox.getByLabel("Internal test application").selectOption("a1");
  await sandbox.getByRole("button",{name:"Load profile status"}).click();
  await sandbox.getByRole("tab",{name:"Transaction tests"}).click();
  await sandbox.getByRole("button",{name:"Load mandate drafts"}).click();
  await expect(sandbox.getByText("LOCAL-PLAN",{exact:true})).toBeVisible();
  await sandbox.getByRole("button",{name:"Load installments"}).click();
  await expect(sandbox.getByText("No installments yet.")).toBeVisible();
  await sandbox.getByLabel("Installment amount (lisente)").fill("5000");
  await sandbox.getByRole("button",{name:"Generate test schedule"}).click();
  await expect(sandbox.getByText("Planned · version 0")).toBeVisible();
  const preview=sandbox.getByRole("region",{name:"Hypothetical repayment preview"});
  await expect(preview.getByRole("button",{name:"Calculate test repayment"})).toBeDisabled();
  await preview.getByLabel("Hypothetical outstanding debt (lisente)").fill("3500");
  await preview.getByLabel("Requested repayment (lisente)").fill("5000");
  await preview.getByRole("button",{name:"Calculate test repayment"}).click();
  await expect(preview.getByText("Amount change requires permission",{exact:true})).toBeVisible();
  await expect(preview.getByText("Proposed amount: M0.00",{exact:true})).toBeVisible();
  await preview.getByRole("checkbox").check();
  await expect(preview.getByText("Amount change requires permission",{exact:true})).toHaveCount(0);
  await preview.getByRole("button",{name:"Calculate test repayment"}).click();
  await expect(preview.getByText("Proposed amount: M35.00",{exact:true})).toBeVisible();
  await expect(preview.getByText("Hypothetical remaining debt: M0.00",{exact:true})).toBeVisible();
  malformedPreview=true;
  await preview.getByRole("button",{name:"Calculate test repayment"}).click();
  await expect(sandbox.getByText("Repayment preview blocked or unverified. Reload installments before retrying.",{exact:true})).toBeVisible();
  await expect(preview.getByText("Proposed amount: M35.00",{exact:true})).toHaveCount(0);
  malformedPreview=false;
  await preview.getByRole("button",{name:"Calculate test repayment"}).click();
  await expect(preview.getByText("Proposed amount: M35.00",{exact:true})).toBeVisible();
  await sandbox.getByRole("button",{name:"Hold locally"}).click();
  await expect(sandbox.getByText("Locally held · version 1")).toBeVisible();
  await expect(preview).toHaveCount(0);
  await expect(sandbox.getByRole("button",{name:"Hold locally"})).toBeDisabled();
  await sandbox.getByRole("button",{name:"Cancel installment"}).click();
  await expect(sandbox.getByText("Cancelled · version 2")).toBeVisible();
  await expect(sandbox.getByRole("button",{name:"Cancel installment"})).toBeDisabled();
  expect(requests).toEqual(["generate","preview","preview","preview","preview","hold","cancel"]);
  await page.getByRole("tab",{name:"Production / Live",exact:true}).click();
  await expect(page.getByRole("button",{name:"Generate test schedule"})).toHaveCount(0);
  await expect(page.getByRole("region",{name:"Hypothetical repayment preview"})).toHaveCount(0);
});


test("fixed Nedbank certification controls require explicit approvals and never replay an observed attempt",async({page})=>{
  let enabled=false,attempt:object|null=null,posts=0,malformed=false;
  const flags={payment_verified:false,provider_certified:false,execution_authorized:false,retry_authorized:false,posting_enabled:false,live_enabled:false};
  const result={schema_version:1,source:"fixed_instrument_certification_test",environment:"sandbox",
    audit_id:"11111111-1111-4111-8111-111111111111",profile_version:2,reference:"cert-debit-"+"1".repeat(32),
    trace:"cert-trace-"+"2".repeat(32),amount_minor:100,currency:"LSL",outcome:"reported_test_approval",
    http_status:200,provider_code:"0",observed_at:"2026-12-05T16:00:00Z",...flags};
  page.on("dialog",dialog=>dialog.accept());
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/auth/me"))return route.fulfill({json:{id:"fixture-admin",full_name:"Fixture Admin",email:"fixture@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/merchants"))return route.fulfill({json:[{id:"m1",name:"Test merchant",status:"active"}]});
    if(path.endsWith("/admin/applications"))return route.fulfill({json:[
      {id:"a1",merchant_id:"m1",name:"Test app",environment:"test",status:"active"},
      {id:"a2",merchant_id:"m1",name:"Second test app",environment:"test",status:"active"},
      {id:"a3",merchant_id:"m1",name:"Live app",environment:"live",status:"active"}]});
    if(path.endsWith("/environment-profiles/sandbox"))return route.fulfill({json:{
      assessment_schema:1,activation_decision:"no_go",authentication_verified:false,network_verified:false,
      local_checks:Object.fromEntries(["dedicated_encryption_key","staged_profile","scope_bound_envelope","credential_format","requested_products","callback_registration","three_ds_return_registration","reporting_configuration","transaction_limit"].map(k=>[k,"pass"])),
      external_checks:Object.fromEntries(["gateway_https_transport","provider_credential_authentication","environment_assignment","currency_and_product_permissions","callback_authentication","three_ds_policy","reporting_access","acquirer_certification","production_release_approval"].map(k=>[k,"unverified"])),
      environment:"sandbox",provider_mode:"Test",gateway:"https://portal.nedsecure.co.za",version:2,state:"staged",configuration_valid:true,authentication:"legacy",currency:"LSL",products:["collections"],reporting_configured:true,callback_configured:true,three_ds_return_configured:true,limit_configured:true,provider_certified:false,dispatch_enabled:false,posting_enabled:false,live_enabled:false
    }});
    if(path.endsWith("/debit-certification-test")){
      expect(path).toContain("/applications/a1/environment-profiles/sandbox/");
      if(route.request().method()==="POST"){
        posts++;
        expect(route.request().postDataJSON()).toEqual({expected_version:2,expiry:"1229",confirm_test_application:true,confirm_legacy_authentication:true,confirm_test_instrument:true,confirm_lsl_test_debit:true});
        attempt=result;
        return route.fulfill({json:{...result,payment_verified:malformed}});
      }
      return route.fulfill({json:{environment:"sandbox",enabled,attempt:malformed&&attempt?{...result,posting_enabled:true}:attempt,retry_authorized:false,posting_enabled:false,live_enabled:false}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/environment-profiles");
  const sandbox=page.getByRole("region",{name:"Sandbox configuration",exact:true});
  await sandbox.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await sandbox.getByLabel("Internal test application").selectOption("a1");
  await sandbox.getByRole("button",{name:"Load profile status"}).click();
  await sandbox.getByRole("tab",{name:"Transaction tests"}).click();
  const panel=sandbox.getByRole("region",{name:"Nedbank Debit certification"});
  const load=panel.getByRole("button",{name:"Load Debit certification status"});
  const run=panel.getByRole("button",{name:"Run approved M1.00 Test Debit"});
  await expect(run).toBeDisabled();
  await load.click();
  await expect(panel.getByText("Certification gate locked",{exact:true})).toBeVisible();
  await expect(run).toBeDisabled();
  enabled=true;
  await load.click();
  await expect(panel.getByText("Certification server opt-in enabled",{exact:true})).toBeVisible();
  await panel.getByLabel("Certification test expiry").fill("1229");
  for(const checkbox of await panel.getByRole("checkbox").all())await checkbox.check();
  await expect(run).toBeEnabled();
  await panel.getByLabel("Certification test expiry").fill("1129");
  await expect(run).toBeDisabled();
  await panel.getByLabel("Certification test expiry").fill("1229");
  for(const checkbox of await panel.getByRole("checkbox").all())await checkbox.check();
  malformed=true;
  await run.click();
  await expect(sandbox.getByText("Certification status or outcome unavailable. Reload attempt history before proceeding. Never replay an uncertain debit.",{exact:true})).toBeVisible();
  await expect(run).toBeDisabled();
  await load.click();
  await expect(panel.getByText("Load certification status",{exact:true})).toBeVisible();
  await expect(run).toBeDisabled();
  malformed=false;
  await load.click();
  await expect(panel.getByText("reported test approval",{exact:true})).toBeVisible();
  await expect(panel.getByText("Attempt recorded — no replay",{exact:true})).toBeVisible();
  await expect(run).toBeDisabled();
  attempt={...result,outcome:"started",http_status:null,provider_code:null,observed_at:null};
  await load.click();
  await expect(panel.getByText("Interrupted or in progress — reconciliation required",{exact:true})).toBeVisible();
  await expect(run).toBeDisabled();
  await sandbox.getByLabel("Internal test application").selectOption("a2");
  await expect(panel.getByText("Load certification status",{exact:true})).toBeVisible();
  await expect(run).toBeDisabled();
  await page.getByRole("tab",{name:"Production / Live",exact:true}).click();
  await expect(page.getByRole("region",{name:"Nedbank Debit certification"})).toHaveCount(0);
  expect(posts).toBe(1);
});

test("certification reconciliation binds read-only status evidence to the original attempt",async({page})=>{
  let enabled=false,malformed=false,posts=0,version=2;
  let observations:object[]=[];
  const flags={payment_verified:false,provider_certified:false,execution_authorized:false,retry_authorized:false,posting_enabled:false,live_enabled:false};
  const result={schema_version:1,source:"fixed_instrument_certification_test",environment:"sandbox",
    audit_id:"11111111-1111-4111-8111-111111111111",profile_version:2,reference:"cert-debit-"+"1".repeat(32),
    trace:"cert-trace-"+"2".repeat(32),amount_minor:100,currency:"LSL",outcome:"reported_test_approval",
    http_status:200,provider_code:"0",observed_at:"2026-12-05T16:00:00Z",...flags};
  page.on("dialog",dialog=>dialog.accept());
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/auth/me"))return route.fulfill({json:{id:"fixture-admin",full_name:"Fixture Admin",email:"fixture@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/merchants"))return route.fulfill({json:[{id:"m1",name:"Test merchant",status:"active"}]});
    if(path.endsWith("/admin/applications"))return route.fulfill({json:[
      {id:"a1",merchant_id:"m1",name:"Test app",environment:"test",status:"active"},
      {id:"a2",merchant_id:"m1",name:"Second test app",environment:"test",status:"active"},
      {id:"a3",merchant_id:"m1",name:"Live app",environment:"live",status:"active"}]});
    if(path.endsWith("/environment-profiles/sandbox"))return route.fulfill({json:{
      assessment_schema:1,activation_decision:"no_go",authentication_verified:false,network_verified:false,
      local_checks:Object.fromEntries(["dedicated_encryption_key","staged_profile","scope_bound_envelope","credential_format","requested_products","callback_registration","three_ds_return_registration","reporting_configuration","transaction_limit"].map(k=>[k,"pass"])),
      external_checks:Object.fromEntries(["gateway_https_transport","provider_credential_authentication","environment_assignment","currency_and_product_permissions","callback_authentication","three_ds_policy","reporting_access","acquirer_certification","production_release_approval"].map(k=>[k,"unverified"])),
      environment:"sandbox",provider_mode:"Test",gateway:"https://portal.nedsecure.co.za",version,state:"staged",configuration_valid:true,authentication:"legacy",currency:"LSL",products:["collections"],reporting_configured:true,callback_configured:true,three_ds_return_configured:true,limit_configured:true,provider_certified:false,dispatch_enabled:false,posting_enabled:false,live_enabled:false
    }});
    const observation={...result,source:"certification_status_enquiry",audit_id:"22222222-2222-4222-8222-222222222222",
      debit_audit_id:result.audit_id,comparison:"consistent_reported_outcome"};
    if(path.endsWith("/debit-certification-test/status")){
      expect(path).toContain("/applications/a1/environment-profiles/sandbox/");
      if(route.request().method()==="POST"){
        posts++;
        expect(route.request().postDataJSON()).toEqual({expected_version:2,debit_audit_id:result.audit_id,
          confirm_test_application:true,confirm_legacy_authentication:true,confirm_readonly_only:true});
        observations=[observation];
        return route.fulfill({json:observation});
      }
      return route.fulfill({json:{environment:"sandbox",enabled,observations:malformed?[{...observation,trace:"cert-trace-"+"3".repeat(32)}]:observations,
        retry_authorized:false,posting_enabled:false,live_enabled:false}});
    }
    if(path.endsWith("/debit-certification-test")){
      expect(route.request().method()).toBe("GET");
      return route.fulfill({json:{environment:"sandbox",enabled:false,attempt:result,retry_authorized:false,posting_enabled:false,live_enabled:false}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/environment-profiles");
  const sandbox=page.getByRole("region",{name:"Sandbox configuration",exact:true});
  await sandbox.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await sandbox.getByLabel("Internal test application").selectOption("a1");
  await sandbox.getByRole("button",{name:"Load profile status"}).click();
  await sandbox.getByRole("tab",{name:"Transaction tests"}).click();
  const panel=sandbox.getByRole("region",{name:"Certification reconciliation",exact:true});
  const load=panel.getByRole("button",{name:"Load status observation history"});
  const send=panel.getByRole("button",{name:"Send approved certification status enquiry"});
  const reloadDebit=sandbox.getByRole("button",{name:"Load Debit certification status"});
  await expect(panel.getByText("Load the original Debit certification attempt first.")).toBeVisible();
  await reloadDebit.click();
  await expect(send).toBeDisabled();
  await load.click();
  await expect(panel.getByText("Read-only server gate locked",{exact:true})).toBeVisible();
  await expect(send).toBeDisabled();
  enabled=true;
  await load.click();
  await expect(panel.getByText("Read-only server opt-in enabled",{exact:true})).toBeVisible();
  await expect(send).toBeDisabled();
  for(const checkbox of await panel.getByRole("checkbox").all())await checkbox.check();
  await expect(send).toBeEnabled();
  await send.click();
  await expect(panel.getByText("Consistent reported outcome",{exact:true})).toBeVisible();
  await expect(panel.getByText("Recorded observations: 1 / 3",{exact:true})).toBeVisible();
  await expect(send).toBeDisabled();
  malformed=true;
  await load.click();
  await expect(panel.getByText("History not loaded",{exact:true})).toBeVisible();
  await expect(send).toBeDisabled();
  malformed=false;
  observations=[{...result,source:"certification_status_enquiry",audit_id:"33333333-3333-4333-8333-333333333333",
    debit_audit_id:result.audit_id,outcome:"started",comparison:"review_required",observed_at:null,http_status:null,provider_code:null}];
  await load.click();
  await expect(panel.getByText("Interrupted status observation — manual review required",{exact:true})).toBeVisible();
  await expect(send).toBeDisabled();
  const base={...result,source:"certification_status_enquiry",debit_audit_id:result.audit_id};
  observations=[
    {...base,audit_id:"44444444-4444-4444-8444-444444444444",comparison:"conflicting_reported_outcome",outcome:"review_required",provider_code:"4"},
    {...base,audit_id:"55555555-5555-4555-8555-555555555555",comparison:"previous_outcome_uncertain"},
    {...base,audit_id:"66666666-6666-4666-8666-666666666666",comparison:"consistent_reported_outcome"}];
  await load.click();
  await expect(panel.getByText("Conflicting reported outcome",{exact:true})).toBeVisible();
  await expect(panel.getByText("Original outcome uncertain",{exact:true})).toBeVisible();
  await expect(panel.getByText("Observation limit reached — manual reconciliation required.",{exact:true})).toBeVisible();
  await expect(send).toBeDisabled();
  version=3;
  await sandbox.getByRole("tab",{name:"Credentials & settings"}).click();
  await sandbox.getByRole("button",{name:"Load profile status"}).click();
  await sandbox.getByRole("tab",{name:"Transaction tests"}).click();
  await reloadDebit.click();
  await load.click();
  await expect(panel.getByText("Current profile differs from the original attempt. Historical evidence only.",{exact:true})).toBeVisible();
  await expect(send).toBeDisabled();
  await sandbox.getByLabel("Internal test application").selectOption("a2");
  await expect(panel.getByText("Load the original Debit certification attempt first.")).toBeVisible();
  await page.getByRole("tab",{name:"Production / Live",exact:true}).click();
  await expect(page.getByRole("region",{name:"Certification reconciliation",exact:true})).toHaveCount(0);
  expect(posts).toBe(1);
});

test("synthetic accounting panel reconciles journals and rejects unsafe or inconsistent evidence",async({page})=>{
  let mode="valid",gets=0;
  const line=(account:string,debit_minor:number,credit_minor:number)=>({account,debit_minor,credit_minor});
  const journal=(event_id:string,collection_id:string,kind:string,lines:object[])=>({event_id,collection_id,kind,reference:"iveri:synthetic:"+event_id,lines});
  const report={schema_version:1,source:"offline_accounting_fixture",currency:"LSL",mode:"provider_direct",event_count:5,journal_count:5,
    journals:[
      journal("synthetic-collection-1","synthetic-payment-1","collection",[line("gateway_fee_receivable",2000,0),line("gateway_fee_revenue",0,2000)]),
      journal("synthetic-refund-1","synthetic-payment-1","refund",[line("gateway_fee_receivable",500,0),line("gateway_fee_revenue",0,500)]),
      journal("synthetic-fee-receipt-1","synthetic-payment-1","fee_receipt",[line("synthetic_fee_cash",1000,0),line("gateway_fee_receivable",0,1000)]),
      journal("synthetic-collection-2","synthetic-payment-2","collection",[line("gateway_fee_receivable",100,0),line("gateway_fee_revenue",0,100)]),
      journal("synthetic-void-2","synthetic-payment-2","void_with_fee_waiver",[line("gateway_fee_revenue",100,0),line("gateway_fee_receivable",0,100)])],
    trial_balance:{gateway_fee_receivable:{debit_minor:2600,credit_minor:1100},gateway_fee_revenue:{debit_minor:100,credit_minor:2600},synthetic_fee_cash:{debit_minor:1000,credit_minor:0}},
    total_debit_minor:3700,total_credit_minor:3700,fee_receivable_minor:1500,hypothetical_fee_revenue_minor:2500,synthetic_fee_cash_minor:1000,
    actual_recognized_revenue_minor:0,merchant_balance_effect_minor:0,provider_certified:false,payment_verified:false,
    settlement_verified:false,execution_authorized:false,posting_enabled:false,live_enabled:false,evidence_sha256:"a".repeat(64)};
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/auth/me"))return route.fulfill({json:{id:"fixture-admin",full_name:"Fixture Admin",email:"fixture@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/merchants"))return route.fulfill({json:[{id:"m1",name:"Test merchant",status:"active"}]});
    if(path.endsWith("/admin/applications"))return route.fulfill({json:[
      {id:"a1",merchant_id:"m1",name:"Test app",environment:"test",status:"active"},
      {id:"a2",merchant_id:"m1",name:"Second test app",environment:"test",status:"active"},
      {id:"a3",merchant_id:"m1",name:"Live app",environment:"live",status:"active"}]});
    if(path.endsWith("/environment-profiles/sandbox"))return route.fulfill({json:{
      assessment_schema:1,activation_decision:"no_go",authentication_verified:false,network_verified:false,
      local_checks:Object.fromEntries(["dedicated_encryption_key","staged_profile","scope_bound_envelope","credential_format","requested_products","callback_registration","three_ds_return_registration","reporting_configuration","transaction_limit"].map(k=>[k,"pass"])),
      external_checks:Object.fromEntries(["gateway_https_transport","provider_credential_authentication","environment_assignment","currency_and_product_permissions","callback_authentication","three_ds_policy","reporting_access","acquirer_certification","production_release_approval"].map(k=>[k,"unverified"])),
      environment:"sandbox",provider_mode:"Test",gateway:"https://portal.nedsecure.co.za",version:2,state:"staged",configuration_valid:true,authentication:"legacy",currency:"LSL",products:["collections"],reporting_configured:true,callback_configured:true,three_ds_return_configured:true,limit_configured:true,provider_certified:false,dispatch_enabled:false,posting_enabled:false,live_enabled:false
    }});
    if(path.endsWith("/accounting-rehearsal")){
      expect(path).toContain("/applications/a1/environment-profiles/sandbox/");
      expect(route.request().method()).toBe("GET");
      gets++;
      if(mode==="unavailable")return route.fulfill({status:503,json:{}});
      if(mode==="posting")return route.fulfill({json:{...report,posting_enabled:true}});
      if(mode==="balance")return route.fulfill({json:{...report,total_credit_minor:3701}});
      if(mode==="merchant")return route.fulfill({json:{...report,merchant_balance_effect_minor:1}});
      if(mode==="duplicate")return route.fulfill({json:{...report,journals:[...report.journals.slice(0,4),report.journals[0]]}});
      if(mode==="line")return route.fulfill({json:{...report,journals:[{...report.journals[0],lines:[line("merchant_payable",2000,0),line("gateway_fee_revenue",0,2000)]},...report.journals.slice(1)]}});
      return route.fulfill({json:report});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/environment-profiles");
  const sandbox=page.getByRole("region",{name:"Sandbox configuration",exact:true});
  await sandbox.getByRole("tab",{name:"Transaction tests"}).click();
  const panel=sandbox.getByRole("region",{name:"Synthetic accounting rehearsal",exact:true});
  const load=panel.getByRole("button",{name:"Load synthetic accounting report"});
  await expect(load).toBeDisabled();
  await sandbox.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await sandbox.getByLabel("Internal test application").selectOption("a1");
  await expect(load).toBeEnabled();
  await load.click();
  const balance=panel.getByRole("table",{name:"Synthetic trial balance"});
  await expect(balance).toBeVisible();
  await expect(balance.getByRole("row",{name:"Total M37.00 M37.00"})).toBeVisible();
  await expect(panel.getByText("Balanced synthetic trial balance · 5 journals",{exact:true})).toBeVisible();
  await expect(panel.getByText("Actual recognized revenue: M0.00 · Posting disabled · Settlement unverified",{exact:true})).toBeVisible();
  for(const bad of ["posting","balance","merchant","duplicate","line","unavailable"]){
    mode=bad;
    await load.click();
    await expect(sandbox.getByText("Accounting rehearsal unavailable or inconsistent. No financial evidence displayed.",{exact:true})).toBeVisible();
    await expect(balance).toHaveCount(0);
  }
  mode="valid";
  await load.click();
  await expect(balance).toBeVisible();
  await sandbox.getByLabel("Internal test application").selectOption("a2");
  await expect(balance).toHaveCount(0);
  await page.getByRole("tab",{name:"Production / Live",exact:true}).click();
  await expect(page.getByRole("region",{name:"Synthetic accounting rehearsal"})).toHaveCount(0);
  expect(gets).toBe(8);
});


test("settlement tab previews synthetic CSV and rejects unsafe evidence",async({page})=>{
  let mode="matched",posts=0,custodyPosts=0;
  const blockers=["nedbank_certification_required","independent_transaction_evidence_required","authenticated_bank_settlement_required","approved_merchant_agreement_required","production_activation_required"];
  const accounting={schema_version:1,source:"offline_accounting_fixture",currency:"LSL",mode:"provider_direct",
    event_count:1,journal_count:1,journals:[{reference:"iveri:synthetic:synthetic-event-1",event_id:"synthetic-event-1",collection_id:"synthetic-1",kind:"collection",lines:[
      {account:"gateway_fee_receivable",debit_minor:2000,credit_minor:0},{account:"gateway_fee_revenue",debit_minor:0,credit_minor:2000}]}],
    trial_balance:{gateway_fee_receivable:{debit_minor:2000,credit_minor:0},gateway_fee_revenue:{debit_minor:0,credit_minor:2000},synthetic_fee_cash:{debit_minor:0,credit_minor:0}},
    total_debit_minor:2000,total_credit_minor:2000,fee_receivable_minor:2000,hypothetical_fee_revenue_minor:2000,synthetic_fee_cash_minor:0,
    actual_recognized_revenue_minor:0,merchant_balance_effect_minor:0,provider_certified:false,payment_verified:false,settlement_verified:false,
    execution_authorized:false,posting_enabled:false,live_enabled:false,evidence_sha256:"c".repeat(64)};
  const rehearsal={schema_version:1,source:"offline_posting_rehearsal",currency:"LSL",pricing:"default_card_collection_fixture",
    status:"preview_available",blockers,accounting,evidence_sha256:"d".repeat(64),posting_enabled:false,execution_authorized:false,settlement_verified:false,persisted:false};
  const report={posting_rehearsal:rehearsal,schema_version:1,format:"internal_normalized_csv",source:"offline_fixture",currency:"LSL",
    outcome:"matched_fixture",reasons:[],transaction_discrepancies:0,deposit_count:1,
    expected_provider_net_minor:197000,reported_provider_net_minor:197000,bank_total_minor:197000,
    bank_difference_minor:0,transaction_net_difference_minor:0,evidence_sha256:"b".repeat(64),
    commission_billed_separately:true,bank_authenticated:false,persisted:false,settlement_verified:false,posting_enabled:false,execution_authorized:false};
  const line=(account:string,debit_minor:number,credit_minor:number)=>({account,debit_minor,credit_minor});
  const custodyAccounting={gross_minor:200000,provider_cost_minor:3000,hypothetical_commission_minor:2000,merchant_payable_minor:195000,synthetic_payout_minor:100000,outstanding_merchant_payable_minor:95000,synthetic_custody_cash_minor:97000,hypothetical_retained_commission_minor:2000,actual_recognized_revenue_minor:0,merchant_balance_effect_minor:0,actual_payout_minor:0,journal_count:3,total_debit_minor:494000,total_credit_minor:494000,
    journals:[{reference:"iveri:custody:"+"a".repeat(40),kind:"collection",lines:[line("provider_clearing",197000,0),line("merchant_payable",0,195000),line("gateway_fee_revenue",0,2000)]},
      {reference:"iveri:custody:"+"b".repeat(40),kind:"bank_receipt",lines:[line("synthetic_custody_cash",197000,0),line("provider_clearing",0,197000)]},
      {reference:"iveri:custody:"+"c".repeat(40),kind:"merchant_payout",lines:[line("merchant_payable",100000,0),line("synthetic_custody_cash",0,100000)]}],
    trial_balance:{provider_clearing:{debit_minor:197000,credit_minor:197000},merchant_payable:{debit_minor:100000,credit_minor:195000},gateway_fee_revenue:{debit_minor:0,credit_minor:2000},synthetic_custody_cash:{debit_minor:197000,credit_minor:100000}}};
  const custody={schema_version:1,source:"offline_custody_fixture",mode:"payfac_custody",currency:"LSL",pricing:"default_card_collection_fixture",outcome:"matched_fixture",status:"preview_available",reasons:[],blockers:[...blockers,"approved_payfac_custody_required"],evidence_sha256:"e".repeat(64),provider_net_minor:197000,bank_total_minor:197000,bank_difference_minor:0,bank_authenticated:false,settlement_verified:false,posting_enabled:false,execution_authorized:false,payout_authorized:false,persisted:false,live_enabled:false,accounting:custodyAccounting};
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/auth/me"))return route.fulfill({json:{id:"fixture-admin",full_name:"Fixture Admin",email:"fixture@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/merchants"))return route.fulfill({json:[{id:"m1",name:"Test merchant",status:"active"}]});
    if(path.endsWith("/admin/applications"))return route.fulfill({json:[
      {id:"a1",merchant_id:"m1",name:"Test app",environment:"test",status:"active"},
      {id:"a2",merchant_id:"m1",name:"Second test app",environment:"test",status:"active"},
      {id:"a3",merchant_id:"m1",name:"Live app",environment:"live",status:"active"}]});
    if(path.endsWith("/settlement-cases/custody-preview")){
      expect(path).toContain("/merchants/m1/applications/a1/");
      expect(route.request().method()).toBe("POST");
      expect(route.request().postDataJSON().settlement_model).toBe("payfac_custody");
      expect(route.request().postDataJSON().payouts).toEqual([{reference:"fixture-payout",amount_minor:100000}]);
      custodyPosts++;
      if(mode==="unsafe-custody")return route.fulfill({json:{...custody,payout_authorized:true}});
      if(mode==="wrong-custody")return route.fulfill({json:{...custody,accounting:{...custodyAccounting,synthetic_custody_cash_minor:97001}}});
      return route.fulfill({json:custody});
    }
    if(path.endsWith("/settlement-cases/csv-preview")){
      expect(path).toContain("/merchants/m1/applications/a1/");
      expect(route.request().method()).toBe("POST");
      const data=route.request().postDataJSON();
      expect(data.expected).toEqual([{recon_reference:"00000001",gross_minor:200000,provider_cost_minor:3000}]);
      expect(data.bank_csv).toContain("fixture-1");
      posts++;
      if(mode==="unsafe")return route.fulfill({json:{...report,posting_enabled:true}});
      if(mode==="unsafe-rehearsal")return route.fulfill({json:{...report,posting_rehearsal:{...rehearsal,posting_enabled:true}}});
      if(mode==="wrong-commission")return route.fulfill({json:{...report,posting_rehearsal:{...rehearsal,accounting:{...accounting,fee_receivable_minor:2001}}}});
      if(mode==="invalid")return route.fulfill({json:{...report,bank_difference_minor:1}});
      if(mode==="unavailable")return route.fulfill({status:503,json:{}});
      if(mode==="mismatch")return route.fulfill({json:{...report,outcome:"review_required",reasons:["bank_net_mismatch"],bank_total_minor:196900,bank_difference_minor:-100,posting_rehearsal:{...rehearsal,status:"blocked",accounting:null,blockers:[...blockers,"settlement_discrepancy"]}}});
      return route.fulfill({json:report});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/environment-profiles");
  const sandbox=page.getByRole("region",{name:"Sandbox configuration",exact:true});
  await sandbox.getByRole("tab",{name:"Settlement reconciliation",exact:true}).click();
  const panel=sandbox.getByRole("region",{name:"Synthetic bank settlement preview"});
  const sample=panel.getByRole("button",{name:"Load synthetic settlement example"});
  const preview=panel.getByRole("button",{name:"Preview synthetic settlement"});
  await expect(sample).toBeDisabled();
  await sandbox.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await sandbox.getByLabel("Internal test application").selectOption("a1");
  await expect(panel.getByLabel("Settlement model")).toHaveValue("provider_direct");
  await sample.click();
  await preview.click();
  await expect(panel.getByText("Synthetic settlement matched",{exact:true})).toBeVisible();
  await expect(panel.getByText("Bank unauthenticated · Not persisted · Posting disabled",{exact:true})).toBeVisible();
  await expect(panel.getByText("Actual posting blocked",{exact:true})).toBeVisible();
  await expect(panel.getByText("Hypothetical commission receivable: M20.00 · 1 balanced synthetic journals",{exact:true})).toBeVisible();
  mode="mismatch";
  await panel.getByLabel("Normalized bank CSV").fill("acquirer,merchant_usn,cycle,deposit_reference,amount_minor,currency\nNedbank-fixture,000001,00001,fixture-1,196900,LSL\n");
  await expect(panel.getByText("Synthetic settlement matched",{exact:true})).toHaveCount(0);
  await preview.click();
  await expect(panel.getByText("Settlement fixture requires review",{exact:true})).toBeVisible();
  await expect(panel.getByText("bank net mismatch",{exact:true})).toBeVisible();
  await expect(panel.getByText("No journal preview available.",{exact:true})).toBeVisible();
  for(const bad of ["unsafe","unsafe-rehearsal","wrong-commission","invalid","unavailable"]){
    mode=bad;await preview.click();
    await expect(sandbox.getByText("Settlement preview unavailable or invalid. Check synthetic inputs and scope. No settlement evidence displayed.",{exact:true})).toBeVisible();
    await expect(panel.getByText("Bank unauthenticated · Not persisted · Posting disabled",{exact:true})).toHaveCount(0);
  }
  await panel.getByLabel("Expected collection rows").fill("bad");
  await preview.click();
  await expect(sandbox.getByText("Settlement preview unavailable or invalid. Check synthetic inputs and scope. No settlement evidence displayed.",{exact:true})).toBeVisible();
  expect(posts).toBe(7);
  await panel.getByLabel("Settlement model").selectOption("payfac_custody");
  await sample.click();
  await preview.click();
  await expect(panel.getByText("Synthetic custody settlement matched",{exact:true})).toBeVisible();
  await expect(panel.getByText("Actual posting and payouts blocked · No funds moved",{exact:true})).toBeVisible();
  await expect(panel.getByText("Synthetic custody trial balance",{exact:true})).toBeVisible();
  for(const bad of ["unsafe-custody","wrong-custody"]){
    mode=bad;await preview.click();
    await expect(sandbox.getByText("Settlement preview unavailable or invalid. Check synthetic inputs and scope. No settlement evidence displayed.",{exact:true})).toBeVisible();
    await expect(panel.getByText("Synthetic custody settlement matched",{exact:true})).toHaveCount(0);
  }
  expect(custodyPosts).toBe(3);
  await sandbox.getByLabel("Internal test application").selectOption("a2");
  await expect(panel.getByLabel("Normalized bank CSV")).toHaveValue("");
  await expect(panel.getByLabel("Settlement model")).toHaveValue("provider_direct");
  await expect(preview).toBeDisabled();
  await page.getByRole("tab",{name:"Production / Live",exact:true}).click();
  await expect(page.getByRole("tab",{name:"Settlement reconciliation",exact:true})).toHaveCount(0);
});


test("sandbox certification inventory is read only and does not promote reported evidence",async({page})=>{
  let unsafe=false,gets=0;
  const inventory={schema_version:1,environment:"sandbox",source:"internal_evidence_inventory",profile_version:1,profile_valid:true,
    checks:{offline_transaction_suite:"offline_only",gateway_enquiry:"reported_only",tokenization:"reported_only",debit_attempt:"review_required",status_observations:"review_required"},
    merchant_debit_attempt_reserved:true,network_switches:{readonly:false,tokenization:false,debit_test:false},
    external_blockers:["bank_approved_test_instrument_and_application","nedbank_sandbox_certification","native_authenticated_settlement_report","approved_merchant_commercial_terms","certified_financial_posting","production_activation_approval"],
    release_decision:"no_go",provider_certified:false,payment_verified:false,settlement_verified:false,retry_authorized:false,
    execution_authorized:false,dispatch_enabled:false,posting_enabled:false,live_enabled:false};
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/auth/me"))return route.fulfill({json:{id:"fixture-admin",full_name:"Fixture Admin",email:"fixture@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/merchants"))return route.fulfill({json:[{id:"m1",name:"Test merchant",status:"active"}]});
    if(path.endsWith("/admin/applications"))return route.fulfill({json:[
      {id:"a1",merchant_id:"m1",name:"Test app",environment:"test",status:"active"},
      {id:"a2",merchant_id:"m1",name:"Second test app",environment:"test",status:"active"},
      {id:"a3",merchant_id:"m1",name:"Live app",environment:"live",status:"active"}]});
    if(path.endsWith("/certification-readiness")){
      expect(route.request().method()).toBe("GET");
      expect(path).toContain("/merchants/m1/applications/a1/");
      gets++;return route.fulfill({json:{...inventory,provider_certified:unsafe}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/environment-profiles");
  const sandbox=page.getByRole("region",{name:"Sandbox configuration",exact:true});
  await sandbox.getByRole("tab",{name:"Readiness & validation",exact:true}).click();
  const panel=sandbox.getByRole("region",{name:"Certification readiness inventory"});
  const refresh=panel.getByRole("button",{name:"Refresh certification inventory"});
  await expect(refresh).toBeDisabled();
  await sandbox.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await sandbox.getByLabel("Internal test application").selectOption("a1");
  await refresh.click();
  await expect(panel.getByText("Provider uncertified · Posting disabled · Live disabled",{exact:true})).toBeVisible();
  await expect(panel.getByText("A merchant-wide Debit attempt is reserved. Never replay it.",{exact:true})).toBeVisible();
  await expect(panel.getByText("Reported result only",{exact:true})).toHaveCount(2);
  await expect(panel.getByText("Server gate locked",{exact:true})).toHaveCount(3);
  unsafe=true;await refresh.click();
  await expect(sandbox.getByText("Certification inventory unavailable or inconsistent. Reload profile status; no certification is displayed.",{exact:true})).toBeVisible();
  await expect(panel.getByText("Reported result only",{exact:true})).toHaveCount(0);
  unsafe=false;await refresh.click();
  await expect(panel.getByText("Offline checks only",{exact:true})).toBeVisible();
  await sandbox.getByLabel("Internal test application").selectOption("a2");
  await expect(panel.getByText("Offline checks only",{exact:true})).toHaveCount(0);
  await page.getByRole("tab",{name:"Production / Live",exact:true}).click();
  await expect(page.getByRole("region",{name:"Certification readiness inventory"})).toHaveCount(0);
  expect(gets).toBe(3);
});


test("native report archive rehearsal stays offline and rejects unsafe responses",async({page})=>{
  let unsafe=false,gets=0;
  const report={schema_version:1,environment:"sandbox",source:"fixed_archive_fixtures",
    checks:{empty_envelope:"unverified_only",unknown_rows:"unverified_only",count_conflict:"rejected",wrong_filename:"rejected",path_traversal:"rejected",extra_member:"rejected",xml_declaration:"rejected",wrong_direction:"rejected"},
    blockers:["nedbank_report_schema","authenticated_redacted_sample","bank_approved_settlement_mapping"],
    native_schema_verified:false,bank_authenticated:false,rows_extracted:false,settlement_verified:false,persisted:false,network_requested:false,posting_enabled:false,live_enabled:false};
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/auth/me"))return route.fulfill({json:{id:"fixture-admin",full_name:"Fixture Admin",email:"fixture@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/merchants"))return route.fulfill({json:[{id:"m1",name:"Test merchant",status:"active"}]});
    if(path.endsWith("/admin/applications"))return route.fulfill({json:[
      {id:"a1",merchant_id:"m1",name:"Test app",environment:"test",status:"active"},
      {id:"a2",merchant_id:"m1",name:"Second test app",environment:"test",status:"active"},
      {id:"a3",merchant_id:"m1",name:"Live app",environment:"live",status:"active"}]});
    if(path.endsWith("/report-rehearsal")){
      expect(route.request().method()).toBe("GET");
      expect(path).toContain("/merchants/m1/applications/a1/environment-profiles/sandbox/");
      gets++;return route.fulfill({json:{...report,bank_authenticated:unsafe}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/environment-profiles");
  const sandbox=page.getByRole("region",{name:"Sandbox configuration",exact:true});
  await sandbox.getByRole("tab",{name:"Settlement reconciliation",exact:true}).click();
  const panel=sandbox.getByRole("region",{name:"Native report archive rehearsal"});
  const run=panel.getByRole("button",{name:"Run offline archive checks"});
  await expect(run).toBeDisabled();
  await sandbox.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await sandbox.getByLabel("Internal test application").selectOption("a1");
  await run.click();
  await expect(panel.getByText("Unverified envelope only",{exact:true})).toHaveCount(2);
  await expect(panel.getByText("Rejected as expected",{exact:true})).toHaveCount(6);
  await expect(panel.getByText("Bank unauthenticated · Rows not extracted · Posting disabled",{exact:true})).toBeVisible();
  unsafe=true;await run.click();
  await expect(sandbox.getByText("Archive rehearsal unavailable or inconsistent. No report evidence displayed.",{exact:true})).toBeVisible();
  await expect(panel.getByText("Unverified envelope only",{exact:true})).toHaveCount(0);
  unsafe=false;await run.click();
  await expect(panel.getByText("Unverified envelope only",{exact:true})).toHaveCount(2);
  await sandbox.getByLabel("Internal test application").selectOption("a2");
  await expect(panel.getByText("Unverified envelope only",{exact:true})).toHaveCount(0);
  await page.getByRole("tab",{name:"Production / Live",exact:true}).click();
  await expect(page.getByRole("region",{name:"Native report archive rehearsal"})).toHaveCount(0);
  expect(gets).toBe(3);
});


test("report request preparation uses encrypted profile version and never accepts live outcomes",async({page})=>{
  let unsafe=false,posts=0;
  const report={schema_version:1,environment:"sandbox",profile_version:1,source:"local_request_preparation",command:"RECON",mode:"Test",format:"XML",
    request_prepared:true,bank_authenticated:false,network_requested:false,settlement_verified:false,persisted:false,posting_enabled:false,live_enabled:false};
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/auth/me"))return route.fulfill({json:{id:"fixture-admin",full_name:"Fixture Admin",email:"fixture@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/merchants"))return route.fulfill({json:[{id:"m1",name:"Test merchant",status:"active"}]});
    if(path.endsWith("/admin/applications"))return route.fulfill({json:[{id:"a1",merchant_id:"m1",name:"Test app",environment:"test",status:"active"},{id:"a2",merchant_id:"m1",name:"Second test",environment:"test",status:"active"}]});
    if(path.endsWith("/environment-profiles/sandbox"))return route.fulfill({json:{
      assessment_schema:1,activation_decision:"no_go",authentication_verified:false,network_verified:false,
      local_checks:Object.fromEntries(["dedicated_encryption_key","staged_profile","scope_bound_envelope","credential_format","requested_products","callback_registration","three_ds_return_registration","reporting_configuration","transaction_limit"].map(k=>[k,"pass"])),
      external_checks:Object.fromEntries(["gateway_https_transport","provider_credential_authentication","environment_assignment","currency_and_product_permissions","callback_authentication","three_ds_policy","reporting_access","acquirer_certification","production_release_approval"].map(k=>[k,"unverified"])),
      environment:"sandbox",provider_mode:"Test",gateway:"https://portal.nedsecure.co.za",version:1,state:"staged",configuration_valid:true,authentication:"legacy",currency:"LSL",products:["collections"],reporting_configured:true,callback_configured:true,three_ds_return_configured:true,limit_configured:true,provider_certified:false,dispatch_enabled:false,posting_enabled:false,live_enabled:false}});
    if(path.endsWith("/report-request-rehearsal")){
      expect(path).toContain("/merchants/m1/applications/a1/environment-profiles/sandbox/");
      expect(route.request().method()).toBe("POST");
      expect(route.request().postDataJSON()).toEqual({expected_version:1,acquirer_cycle:"00001"});
      posts++;return route.fulfill({json:{...report,network_requested:unsafe}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/environment-profiles");
  const sandbox=page.getByRole("region",{name:"Sandbox configuration",exact:true});
  await sandbox.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await sandbox.getByLabel("Internal test application").selectOption("a1");
  await sandbox.getByRole("button",{name:"Load profile status"}).click();
  await sandbox.getByRole("tab",{name:"Settlement reconciliation"}).click();
  const panel=sandbox.getByRole("region",{name:"Reporting request preparation"});
  const prepare=panel.getByRole("button",{name:"Prepare reporting request offline"});
  await expect(prepare).toBeDisabled();
  await panel.getByLabel("Acquirer cycle").fill("00001");
  await expect(prepare).toBeEnabled();
  await prepare.click();
  await expect(panel.getByRole("status")).toHaveText("Test RECON XML request prepared locally · Bank unauthenticated · Posting disabled");
  unsafe=true;await prepare.click();
  await expect(sandbox.getByText("Report request preparation unavailable or inconsistent. Reload the encrypted profile and check reporting settings.",{exact:true})).toBeVisible();
  await expect(panel.getByRole("status")).toHaveCount(0);
  unsafe=false;await prepare.click();
  await expect(panel.getByRole("status")).toBeVisible();
  await sandbox.getByLabel("Internal test application").selectOption("a2");
  await expect(panel.getByRole("status")).toHaveCount(0);
  await expect(panel.getByLabel("Acquirer cycle")).toHaveValue("");
  await expect(prepare).toBeDisabled();
  await page.getByRole("tab",{name:"Production / Live",exact:true}).click();
  await expect(page.getByRole("region",{name:"Reporting request preparation"})).toHaveCount(0);
  expect(posts).toBe(3);
});

test("PayFac company administration keeps synthetic profiles scoped and payments locked", async ({page})=>{
  const master="10000000-0000-4000-8000-000000000001", alpha="10000000-0000-4000-8000-000000000002", beta="10000000-0000-4000-8000-000000000003";
  const ma="20000000-0000-4000-8000-000000000001", aa="20000000-0000-4000-8000-000000000002", ba="20000000-0000-4000-8000-000000000003";
  const profile={application_id:aa,master_application_id:ma,master_profile_version:1,sub_id:"TEST-ALPHA",name:"Synthetic Alpha",city:"Maseru",region:"Maseru",postal_code:"100",address:"Synthetic Street",category_code:"5311",state:"pending",
    settlement_reference:"30000000-0000-4000-8000-000000000001",funding_reference:"30000000-0000-4000-8000-000000000002",
    settlement_model:"provider_direct",source:"sandbox_rehearsal",bank_accounts_verified:false,provider_certified:false,dispatch_enabled:false,posting_enabled:false,execution_authorized:false,live_enabled:false};
  let created=false, state="pending";
  const actions:string[]=[];
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    const method=route.request().method();
    if(path.endsWith("/auth/me"))return route.fulfill({json:{id:"admin",role:"platform_super_admin",full_name:"Administrator",email:"admin@example.invalid"}});
    if(path.endsWith("/admin/merchant-network/master"))return route.fulfill({json:{merchant_id:master,active:true}});
    if(path.endsWith("/admin/merchants"))return route.fulfill({json:[{id:master,name:"Master",status:"active"},{id:alpha,name:"Alpha",status:"active"},{id:beta,name:"Beta",status:"active"}]});
    if(path.endsWith("/admin/applications"))return route.fulfill({json:[{id:ma,merchant_id:master,name:"Master Test",environment:"test",status:"active"},{id:aa,merchant_id:alpha,name:"Alpha Test",environment:"test",status:"active"},{id:ba,merchant_id:beta,name:"Beta Test",environment:"test",status:"active"},{id:"20000000-0000-4000-8000-000000000004",merchant_id:alpha,name:"Alpha Live",environment:"live",status:"active"}]});
    if(path.includes("/admin/iveri/payfac/")){
      actions.push(method+" "+path);
      if(path.endsWith("/applications/"+ba))return route.fulfill({status:404,json:{}});
      expect(path).toContain("/merchants/"+alpha+"/applications/"+aa);
      if(path.endsWith("/review")){state="reviewed";return route.fulfill({json:{...profile,state}});}
      if(path.endsWith("/suspend")){state="suspended";return route.fulfill({json:{...profile,state}});}
      if(path.endsWith("/route-preview"))return route.fulfill({json:{...profile,state,provider_mode:"Test",merchant_fields:{MerchantSubID:"TEST-ALPHA",MerchantName:"Synthetic Alpha",MerchantCity:"Maseru",MerchantRegion:"Maseru",MerchantPostalCode:"100",MerchantAddress:"Synthetic Street",MerchantCategoryCode:"5311"}}});
      if(method==="POST"){
        const data=route.request().postDataJSON();
        expect(data.master_application_id).toBe(ma);
        expect(data.sub_id).toBe("TEST-ALPHA");
        expect(data.settlement_reference).not.toBe(data.funding_reference);
        expect(data).not.toHaveProperty("live_enabled");
        created=true;return route.fulfill({status:201,json:profile});
      }
      return route.fulfill(created?{json:{...profile,state}}:{status:404,json:{}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard");
  await page.getByRole("button",{name:"Open iVeri"}).click();
  await page.locator("nav").getByRole("link",{name:"PayFac companies",exact:true}).click();
  await expect(page.getByRole("heading",{name:"PayFac companies"})).toBeVisible();
  await expect(page.getByLabel("Lending company",{exact:true}).locator("option")).toHaveText(["Choose company","Alpha","Beta"]);
  await page.getByLabel("Lending company",{exact:true}).selectOption(alpha);
  await expect(page.getByLabel("Company test application").locator("option")).toHaveText(["Choose test application","Alpha Test"]);
  await page.getByLabel("Company test application").selectOption(aa);
  await page.getByRole("button",{name:"Load company profile"}).click();
  await page.getByLabel("Master test application").selectOption(ma);
  for(const [label,value] of [["Synthetic submerchant ID","TEST-ALPHA"],["Synthetic company name","Synthetic Alpha"],["City","Maseru"],["Region","Maseru"],["Postal code","100"],["Synthetic address","Synthetic Street"],["Test merchant category code","5311"]]){
    await page.getByLabel(label,{exact:true}).fill(value);
  }
  await expect(page.getByRole("button",{name:"Propose test profile"})).toBeDisabled();
  await page.getByLabel("I confirm all details are synthetic test data.").check();
  await page.getByRole("button",{name:"Propose test profile"}).click();
  await expect(page.getByRole("heading",{name:"Company profile · pending"})).toBeVisible();
  await expect(page.getByText("Bank accounts unverified · provider uncertified · dispatch and posting locked")).toBeVisible();
  page.once("dialog",dialog=>dialog.accept());
  await page.getByRole("button",{name:"Review test profile"}).click();
  await page.getByRole("button",{name:"Preview company route"}).click();
  await expect(page.getByRole("heading",{name:"Test routing descriptors"})).toBeVisible();
  page.once("dialog",dialog=>dialog.accept());
  await page.getByRole("button",{name:"Suspend test profile"}).click();
  await expect(page.getByRole("heading",{name:"Company profile · suspended"})).toBeVisible();
  await expect(page.getByRole("button",{name:"Preview company route"})).toHaveCount(0);
  await page.getByLabel("Lending company",{exact:true}).selectOption(beta);
  await expect(page.getByLabel("Company test application")).toHaveValue("");
  await expect(page.getByRole("region",{name:"Company profile"})).toHaveCount(0);
  await page.getByLabel("Company test application").selectOption(ba);
  await page.getByRole("button",{name:"Load company profile"}).click();
  await expect(page.getByRole("heading",{name:"Propose synthetic company profile"})).toBeVisible();
  expect(actions).toHaveLength(6);
});


test("PayFac settlement tab uses scoped synthetic commission and report APIs", async ({page})=>{
  const master="10000000-0000-4000-8000-000000000001",alpha="10000000-0000-4000-8000-000000000002",beta="10000000-0000-4000-8000-000000000003";
  const ma="20000000-0000-4000-8000-000000000001",aa="20000000-0000-4000-8000-000000000002",ba="20000000-0000-4000-8000-000000000003";
  const companyRef="30000000-0000-4000-8000-000000000001",funding="30000000-0000-4000-8000-000000000002",item="40000000-0000-4000-8000-000000000001",draft="40000000-0000-4000-8000-000000000002",reportId="50000000-0000-4000-8000-000000000001";
  const flags={source:"sandbox_rehearsal",bank_accounts_verified:false,provider_certified:false,split_approved:false,dispatch_enabled:false,posting_enabled:false,execution_authorized:false,live_enabled:false};
  const profile={...flags,application_id:aa,master_application_id:ma,master_profile_version:1,sub_id:"TEST-ALPHA",name:"Synthetic Alpha",city:"Maseru",region:"Maseru",postal_code:"100",address:"Synthetic Street",category_code:"5311",state:"reviewed",settlement_reference:companyRef,funding_reference:funding,settlement_model:"provider_direct"};
  let destinationState="",commissionRef="",unsafe=false,matched=false,suspendedCompany=false,previews=0,matches=0;
  const defaultAllocation={company_bank_minor:970,provider_cost_minor:30,platform_bank_minor:0,illustrative_separate_commission_minor:10,company_net_after_commission_minor:960};
  const splitAllocation={company_bank_minor:960,provider_cost_minor:30,platform_bank_minor:10,illustrative_separate_commission_minor:0,company_net_after_commission_minor:960};
  const masterPath="/admin/iveri/payfac/merchants/"+master+"/applications/"+ma;
  const companyPath="/admin/iveri/payfac/merchants/"+alpha+"/applications/"+aa;
  await page.route("**/api/v1/**",async route=>{
    const pathname=new URL(route.request().url()).pathname,method=route.request().method();
    if(pathname.endsWith("/auth/me"))return route.fulfill({json:{id:"admin",role:"platform_super_admin",full_name:"Administrator",email:"admin@example.invalid"}});
    if(pathname.endsWith("/admin/merchant-network/master"))return route.fulfill({json:{merchant_id:master,active:true}});
    if(pathname.endsWith("/admin/merchants"))return route.fulfill({json:[{id:master,name:"Master",status:"active"},{id:alpha,name:"Alpha",status:"active"},{id:beta,name:"Beta",status:"active"}]});
    if(pathname.endsWith("/admin/applications"))return route.fulfill({json:[{id:ma,merchant_id:master,name:"Master Test",environment:"test",status:"active"},{id:aa,merchant_id:alpha,name:"Alpha Test",environment:"test",status:"active"},{id:ba,merchant_id:beta,name:"Beta Test",environment:"test",status:"active"}]});
    if(pathname.includes("/commission-destination")){
      expect(pathname).toContain(masterPath);
      if(method==="GET"&&!destinationState)return route.fulfill({status:404,json:{}});
      if(pathname.endsWith("/review"))destinationState="reviewed";
      else if(pathname.endsWith("/suspend"))destinationState="suspended";
      else if(method==="POST"){
        const body=route.request().postDataJSON();
        expect(body).toEqual({account_reference:expect.stringMatching(/^[0-9a-f-]{36}$/i),confirm_synthetic_only:true});
        commissionRef=body.account_reference;destinationState="pending";
      }
      return route.fulfill({json:{...flags,master_application_id:ma,master_profile_version:1,account_reference:commissionRef,state:destinationState}});
    }
    if(pathname.endsWith(companyPath))return route.fulfill({json:{...profile,state:suspendedCompany?"suspended":"reviewed"}});
    if(pathname.endsWith("/settlement-preview")){
      expect(pathname).toContain(companyPath+"/installments/"+item);
      expect(method).toBe("POST");
      expect(route.request().postDataJSON()).toEqual({provider_cost_minor:30,confirm_synthetic_only:true});
      previews++;
      return route.fulfill({json:{...flags,execution_authorized:unsafe,invoice_authorized:false,alternatives_mutually_exclusive:true,
        settlement_model:"provider_direct",currency:"LSL",merchant_id:alpha,application_id:aa,installment_id:item,draft_id:draft,
        merchant_sub_id:"TEST-ALPHA",company_settlement_reference:companyRef,commission_destination_role:"platform_master",
        commission_account_reference:destinationState==="reviewed"?commissionRef:null,operation:"recurring",gross_minor:1000,provider_cost_minor:30,commission_minor:10,
        default_separate_invoice:defaultAllocation,candidate_direct_split:splitAllocation}});
    }
    if(pathname.endsWith("/split-reconciliation")){
      expect(pathname).toContain(companyPath+"/installments/"+item);
      if(method==="POST"){
        expect(route.request().postDataJSON()).toEqual({report_reference:reportId,company_reference:companyRef,commission_reference:commissionRef,merchant_sub_id:"TEST-ALPHA",
          gross_minor:1000,provider_cost_minor:30,company_bank_minor:960,platform_bank_minor:10,confirm_synthetic_only:true});
        matched=true;matches++;
      }
      if(!matched)return route.fulfill({status:404,json:{}});
      return route.fulfill({json:{...flags,invoice_authorized:false,settlement_verified:false,candidate_direct_split_only:true,separate_commission_minor:0,state:"synthetic_match",currency:"LSL",settlement_model:"provider_direct",
        application_id:aa,installment_id:item,draft_id:draft,merchant_sub_id:"TEST-ALPHA",report_reference:reportId,company_reference:companyRef,
        commission_reference:commissionRef,gross_minor:1000,provider_cost_minor:30,company_bank_minor:960,platform_bank_minor:10}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/payfac");
  await page.getByRole("tab",{name:"Settlement and commission"}).click();
  const destination=page.getByRole("region",{name:"Master commission destination"});
  await destination.getByLabel("Master collection application").selectOption(ma);
  await destination.getByRole("button",{name:"Load commission destination"}).click();
  await expect(destination.getByRole("button",{name:"Propose commission destination"})).toBeDisabled();
  await destination.getByLabel("Confirm synthetic commission reference only").check();
  await destination.getByRole("button",{name:"Propose commission destination"}).click();
  await expect(destination.getByRole("heading",{name:"Commission destination · pending"})).toBeVisible();
  page.once("dialog",d=>d.accept());
  await destination.getByRole("button",{name:"Review commission destination"}).click();
  await expect(destination.getByRole("heading",{name:"Commission destination · reviewed"})).toBeVisible();
  await page.getByLabel("Lending company",{exact:true}).selectOption(alpha);
  await page.getByLabel("Company test application").selectOption(aa);
  await page.getByRole("button",{name:"Load company profile"}).click();
  const panel=page.getByRole("region",{name:"Company settlement rehearsal"});
  await panel.getByLabel("Test installment UUID").fill(item);
  await panel.getByLabel("Synthetic provider cost (minor units)").fill("30");
  const preview=panel.getByRole("button",{name:"Preview settlement allocation"});
  await expect(preview).toBeDisabled();
  await panel.getByLabel("Confirm synthetic fee preview only").check();
  unsafe=true;await preview.click();
  await expect(panel.getByText("Settlement request unavailable, mismatched or unsafe.",{exact:false})).toBeVisible();
  await expect(panel.getByRole("heading",{name:"Settlement allocation comparison"})).toHaveCount(0);
  unsafe=false;await panel.getByLabel("Confirm synthetic fee preview only").check();await preview.click();
  await expect(panel.getByRole("heading",{name:"Settlement allocation comparison"})).toBeVisible();
  await expect(panel.getByText("Model A · separate commission (default)")).toBeVisible();
  await expect(panel.getByText("Candidate direct split · not approved")).toBeVisible();
  for(const [label,value] of [["Synthetic report reference",reportId],["Reported company reference",companyRef],["Reported commission reference",commissionRef],
      ["Reported gross (minor units)","1000"],["Reported provider cost (minor units)","30"],["Reported company credit (minor units)","960"],["Reported IthutePay credit (minor units)","10"]]){
    await panel.getByLabel(label,{exact:true}).fill(value);
  }
  const match=panel.getByRole("button",{name:"Match synthetic split report"});
  await expect(match).toBeDisabled();
  await panel.getByLabel("Confirm synthetic test report only").check();
  await match.click();
  await expect(panel.getByRole("heading",{name:"Historical synthetic split match"})).toBeVisible();
  await expect(panel.getByText("Bank settlement unverified · invoice and posting disabled")).toBeVisible();
  page.once("dialog",d=>d.accept());await destination.getByRole("button",{name:"Suspend commission destination"}).click();
  await expect(destination.getByRole("heading",{name:"Commission destination · suspended"})).toBeVisible();
  await expect(panel.getByRole("heading",{name:"Settlement allocation comparison"})).toHaveCount(0);
  suspendedCompany=true;await page.getByRole("button",{name:"Load company profile"}).click();
  await panel.getByLabel("Test installment UUID").fill(item);
  await expect(preview).toBeDisabled();
  await panel.getByRole("button",{name:"Load historical split evidence"}).click();
  await expect(panel.getByRole("heading",{name:"Historical synthetic split match"})).toBeVisible();
  await page.getByLabel("Lending company",{exact:true}).selectOption(beta);
  await expect(panel).toHaveCount(0);
  await expect(page.getByText(reportId,{exact:false})).toHaveCount(0);
  expect(previews).toBe(2);expect(matches).toBe(1);
});

test("PayFac disbursement dashboard rehearses scoped beneficiary and loan readiness without execution", async ({page})=>{
  const master="10000000-0000-4000-8000-000000000001",alpha="10000000-0000-4000-8000-000000000002",beta="10000000-0000-4000-8000-000000000003";
  const ma="20000000-0000-4000-8000-000000000001",aa="20000000-0000-4000-8000-000000000002",ba="20000000-0000-4000-8000-000000000003";
  const settlement="30000000-0000-4000-8000-000000000001",funding="30000000-0000-4000-8000-000000000002";
  const borrower="40000000-0000-4000-8000-000000000001",loan="50000000-0000-4000-8000-000000000001";
  const flags={source:"sandbox_rehearsal",bank_accounts_verified:false,provider_certified:false,dispatch_enabled:false,posting_enabled:false,execution_authorized:false,live_enabled:false};
  const scope={application_id:aa,master_application_id:ma,master_profile_version:1,sub_id:"TEST-ALPHA",funding_reference:funding};
  const profile={...flags,...scope,name:"Synthetic Alpha",city:"Maseru",region:"Maseru",postal_code:"100",address:"Synthetic Street",category_code:"5311",settlement_reference:settlement,settlement_model:"provider_direct"};
  const path="/admin/iveri/payfac/merchants/"+alpha+"/applications/"+aa;
  let beneficiaryState="",loanState="",account="",suspended=false,unsafe=false,proposals=0;
  await page.route("**/api/v1/**",async route=>{
    const pathname=new URL(route.request().url()).pathname,method=route.request().method();
    if(pathname.endsWith("/auth/me"))return route.fulfill({json:{id:"admin",role:"platform_super_admin",full_name:"Administrator",email:"admin@example.invalid"}});
    if(pathname.endsWith("/admin/merchant-network/master"))return route.fulfill({json:{merchant_id:master,active:true}});
    if(pathname.endsWith("/admin/merchants"))return route.fulfill({json:[{id:master,name:"Master",status:"active"},{id:alpha,name:"Alpha",status:"active"},{id:beta,name:"Beta",status:"active"}]});
    if(pathname.endsWith("/admin/applications"))return route.fulfill({json:[{id:ma,merchant_id:master,name:"Master Test",environment:"test",status:"active"},{id:aa,merchant_id:alpha,name:"Alpha Test",environment:"test",status:"active"},{id:ba,merchant_id:beta,name:"Beta Test",environment:"test",status:"active"}]});
    if(pathname.endsWith(path))return route.fulfill({json:{...profile,state:suspended?"suspended":"reviewed"}});
    if(pathname.includes("/beneficiaries/")){
      expect(pathname).toContain(path+"/beneficiaries/"+borrower);
      if(method==="GET"&&!beneficiaryState)return route.fulfill({status:404,json:{}});
      if(pathname.endsWith("/review")){expect(method).toBe("POST");beneficiaryState="reviewed";}
      else if(pathname.endsWith("/suspend")){expect(method).toBe("POST");beneficiaryState="suspended";}
      else if(method==="POST"){
        const body=route.request().postDataJSON();
        expect(body).toEqual({account_reference:expect.stringMatching(/^[0-9a-f-]{36}$/i),confirm_synthetic_only:true});
        account=body.account_reference;beneficiaryState="pending";proposals++;
      }
      return route.fulfill({json:{...flags,...scope,borrower_reference:borrower,account_reference:account,state:beneficiaryState,beneficiary_verified:false}});
    }
    if(pathname.includes("/disbursements/")){
      expect(pathname).toContain(path+"/disbursements/"+loan);
      if(method==="GET"&&!loanState)return route.fulfill({status:404,json:{}});
      if(pathname.endsWith("/review")){expect(method).toBe("POST");loanState="reviewed";}
      else if(method==="POST"){
        expect(route.request().postDataJSON()).toEqual({borrower_reference:borrower,principal_minor:100025,commission_bps:200,provider_cost_minor:35,confirm_synthetic_only:true});
        loanState="pending";proposals++;
      }
      const data={...flags,...scope,merchant_id:alpha,borrower_reference:borrower,loan_reference:loan,principal_minor:100025,borrower_credit_minor:100025,commission_bps:200,commission_minor:2001,provider_cost_minor:35,lender_debit_minor:102061,currency:"LSL",state:loanState,funds_flow:"company_direct_to_borrower",commission_model:"separate_charge_candidate",funds_verified:false,bank_disbursement_approved:false};
      if(pathname.endsWith("/readiness")){
        expect(method).toBe("GET");
        const reason=loanState!=="reviewed"?"instruction_not_reviewed":suspended?"route_unavailable":beneficiaryState!=="reviewed"?"beneficiary_not_reviewed":"synthetic_match";
        return route.fulfill({json:{...data,execution_authorized:unsafe,beneficiary_verified:false,rehearsal_ready:reason==="synthetic_match",readiness_reason:reason,beneficiary_account_reference:reason==="synthetic_match"?account:null}});
      }
      return route.fulfill({json:data});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/payfac");
  await page.getByRole("tab",{name:"Loan disbursements"}).click();
  await page.getByLabel("Lending company",{exact:true}).selectOption(alpha);
  await page.getByLabel("Company test application").selectOption(aa);
  await page.getByRole("button",{name:"Load company profile"}).click();
  const scopePanel=page.getByRole("region",{name:"Synthetic borrower scope"});
  const beneficiary=page.getByRole("region",{name:"Synthetic beneficiary"});
  const instruction=page.getByRole("region",{name:"Loan disbursement rehearsal"});
  await scopePanel.getByLabel("Synthetic borrower UUID").fill(borrower);
  await beneficiary.getByRole("button",{name:"Load beneficiary"}).click();
  const proposeBeneficiary=beneficiary.getByRole("button",{name:"Propose beneficiary"});
  await expect(proposeBeneficiary).toBeDisabled();
  await beneficiary.getByLabel("Confirm synthetic beneficiary only").check();
  await proposeBeneficiary.click();
  await expect(beneficiary.getByRole("heading",{name:"Beneficiary · pending"})).toBeVisible();
  page.once("dialog",d=>d.accept());await beneficiary.getByRole("button",{name:"Review beneficiary"}).click();
  await expect(beneficiary.getByRole("heading",{name:"Beneficiary · reviewed"})).toBeVisible();
  await instruction.getByLabel("Synthetic loan UUID").fill(loan);
  await instruction.getByRole("button",{name:"Load loan instruction"}).click();
  await instruction.getByLabel("Principal (minor units)").fill("100025");
  await instruction.getByLabel("Provider cost (minor units)").fill("35");
  const proposeLoan=instruction.getByRole("button",{name:"Propose loan instruction"});
  await expect(proposeLoan).toBeDisabled();
  await instruction.getByLabel("Confirm synthetic loan instruction and fees only").check();
  await proposeLoan.click();
  await expect(instruction.getByRole("heading",{name:"Loan instruction · pending"})).toBeVisible();
  for(const value of ["M1000.25","M20.01","M0.35","M1020.61"])await expect(instruction.getByText(value,{exact:true})).toBeVisible();
  const check=instruction.getByRole("button",{name:"Check disbursement readiness"});
  await check.click();
  await expect(instruction.getByRole("heading",{name:"Rehearsal blocked"})).toBeVisible();
  page.once("dialog",d=>d.accept());await instruction.getByRole("button",{name:"Review loan instruction"}).click();
  await expect(instruction.getByRole("heading",{name:"Loan instruction · reviewed"})).toBeVisible();
  unsafe=true;await check.click();
  await expect(instruction.getByText("Disbursement request unavailable, mismatched or unsafe.",{exact:false})).toBeVisible();
  await expect(instruction.getByRole("heading",{name:"Synthetic readiness match"})).toHaveCount(0);
  unsafe=false;await instruction.getByRole("button",{name:"Load loan instruction"}).click();
  await check.click();
  await expect(instruction.getByRole("heading",{name:"Synthetic readiness match"})).toBeVisible();
  await expect(instruction.getByText("Bank approval, verification and live execution disabled.")).toBeVisible();
  page.once("dialog",d=>d.accept());await beneficiary.getByRole("button",{name:"Suspend beneficiary"}).click();
  await expect(beneficiary.getByRole("heading",{name:"Beneficiary · suspended"})).toBeVisible();
  await expect(instruction.getByRole("heading",{name:"Synthetic readiness match"})).toHaveCount(0);
  await check.click();
  await expect(instruction.getByRole("heading",{name:"Rehearsal blocked"})).toBeVisible();
  suspended=true;await page.getByRole("button",{name:"Load company profile"}).click();
  await scopePanel.getByLabel("Synthetic borrower UUID").fill(borrower);
  await beneficiary.getByRole("button",{name:"Load beneficiary"}).click();
  await expect(beneficiary.getByRole("heading",{name:"Beneficiary · suspended"})).toBeVisible();
  await instruction.getByLabel("Synthetic loan UUID").fill(loan);
  await instruction.getByRole("button",{name:"Load loan instruction"}).click();
  await expect(instruction.getByRole("heading",{name:"Loan instruction · reviewed"})).toBeVisible();
  await check.click();await expect(instruction.getByText("Current funding route or frozen terms unavailable.")).toBeVisible();
  await page.getByLabel("Lending company",{exact:true}).selectOption(beta);
  await expect(scopePanel).toHaveCount(0);
  await expect(page.getByText(account,{exact:false})).toHaveCount(0);
  expect(proposals).toBe(2);
});


test("PayFac developer credential tab issues distinct test scopes and hides secrets on scope changes",async({page})=>{
  const master="11111111-1111-4111-8111-111111111111",alpha="22222222-2222-4222-8222-222222222222",beta="33333333-3333-4333-8333-333333333333";
  const ma="44444444-4444-4444-8444-444444444444",aa="55555555-5555-4555-8555-555555555555",ba="66666666-6666-4666-8666-666666666666";
  const path="/admin/iveri/payfac/merchants/"+alpha+"/applications/"+aa;
  const credentials=path+"/developer-credentials";
  const flags={source:"sandbox_rehearsal",bank_accounts_verified:false,provider_certified:false,dispatch_enabled:false,posting_enabled:false,execution_authorized:false,live_enabled:false};
  const profile={...flags,application_id:aa,master_application_id:ma,master_profile_version:1,sub_id:"TEST-ALPHA",name:"Synthetic Alpha",city:"Maseru",region:"Maseru",postal_code:"100",address:"Synthetic Street",category_code:"5311",settlement_reference:"77777777-7777-4777-8777-777777777777",funding_reference:"88888888-8888-4888-8888-888888888888",settlement_model:"provider_direct",state:"reviewed"};
  const envelope={merchant_id:alpha,application_id:aa,environment:"test",source:"sandbox_rehearsal",dispatch_enabled:false,live_enabled:false};
  const read="payments:disbursements:test",submit="payments:disbursements:submit:test";
  const secrets=["ipb_test_"+"a".repeat(43),"ipb_test_"+"b".repeat(43),"ipb_test_"+"c".repeat(43)];
  type Key={id:string; name:string; prefix:string; last4:string; scopes:string[]; revoked:boolean; expires_at:string; created_at:string; last_used_at:null};
  const rows:Key[]=[];
  let invalid=false, suspended=false, mutations=0;
  const add=(name:string,scope:string)=>{
    const index=rows.length,secret=secrets[index];
    const key={id:["99999999-9999-4999-8999-999999999991","99999999-9999-4999-8999-999999999992","99999999-9999-4999-8999-999999999993"][index],
      name,prefix:secret.slice(0,16),last4:secret.slice(-4),scopes:[scope],revoked:false,expires_at:"2099-01-01T00:00:00Z",created_at:"2026-01-01T00:00:00Z",last_used_at:null};
    rows.push(key);return {key,secret};
  };
  await page.route("**/api/v1/**",async route=>{
    const p=new URL(route.request().url()).pathname,method=route.request().method();
    if(p.endsWith("/auth/me"))return route.fulfill({json:{id:"admin",role:"platform_super_admin",full_name:"Administrator",email:"admin@example.invalid"}});
    if(p.endsWith("/admin/merchant-network/master"))return route.fulfill({json:{merchant_id:master,active:true}});
    if(p.endsWith("/admin/merchants"))return route.fulfill({json:[{id:master,name:"Master",status:"active"},{id:alpha,name:"Alpha",status:"active"},{id:beta,name:"Beta",status:"active"}]});
    if(p.endsWith("/admin/applications"))return route.fulfill({json:[{id:ma,merchant_id:master,name:"Master Test",environment:"test",status:"active"},{id:aa,merchant_id:alpha,name:"Alpha Test",environment:"test",status:"active"},{id:ba,merchant_id:beta,name:"Beta Test",environment:"test",status:"active"}]});
    if(p.endsWith(path))return route.fulfill({json:{...profile,state:suspended?"suspended":"reviewed"}});
    if(p.endsWith(credentials)&&method==="GET")return route.fulfill({json:{...envelope,application_id:invalid?ba:aa,credentials:rows}});
    if(p.endsWith(credentials)&&method==="POST"){
      const body=route.request().postDataJSON();
      expect(body).toEqual({name:expect.any(String),scope:mutations===0?read:submit,validity_days:30});
      const {key,secret}=add(body.name,body.scope);mutations++;
      return route.fulfill({status:201,json:{...envelope,credential:key,secret,replaced_key_id:null}});
    }
    if(p.includes(credentials+"/")&&p.endsWith("/rotate")){
      const old=rows.find(k=>p.includes(k.id))!;
      old.revoked=true;const {key,secret}=add(old.name,old.scopes[0]);mutations++;
      return route.fulfill({status:201,json:{...envelope,credential:key,secret,replaced_key_id:old.id}});
    }
    if(p.includes(credentials+"/")&&p.endsWith("/revoke")){
      const key=rows.find(k=>p.includes(k.id))!;key.revoked=true;mutations++;
      return route.fulfill({json:{...envelope,credential:key}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/payfac");
  await page.getByRole("tab",{name:"Developer integration"}).click();
  await page.getByLabel("Lending company",{exact:true}).selectOption(alpha);
  await page.getByLabel("Company test application").selectOption(aa);
  await page.getByRole("button",{name:"Load company profile"}).click();
  const panel=page.getByRole("region",{name:"PayFac developer credentials"});
  const load=panel.getByRole("button",{name:"Load developer credentials"}),issue=panel.getByRole("button",{name:"Issue PayFac test credential"});
  await expect(issue).toBeDisabled();
  invalid=true;await load.click();
  await expect(panel.getByRole("alert")).toBeVisible();
  await expect(issue).toBeDisabled();
  invalid=false;await load.click();await expect(issue).toBeEnabled();
  await issue.click();await expect(panel.getByText(secrets[0],{exact:true})).toBeVisible();
  await panel.getByRole("button",{name:"Hide developer secret"}).click();
  await expect(panel.getByText(secrets[0],{exact:true})).toHaveCount(0);
  await panel.getByLabel("Developer permission").selectOption(submit);
  await panel.getByLabel("Developer key label").fill("LoanHub proposal rehearsal");
  await issue.click();await expect(panel.getByText(secrets[1],{exact:true})).toBeVisible();
  await page.getByRole("tab",{name:"Company onboarding"}).click();
  await expect(page.getByText(secrets[1],{exact:true})).toHaveCount(0);
  await page.getByRole("tab",{name:"Developer integration"}).click();await load.click();
  await expect(panel.getByText(secrets[1],{exact:true})).toHaveCount(0);
  page.once("dialog",d=>d.accept());
  await panel.getByRole("button",{name:"Rotate LoanHub status rehearsal",exact:true}).click();
  await expect(panel.getByText(secrets[2],{exact:true})).toBeVisible();
  suspended=true;await page.getByRole("button",{name:"Load company profile"}).click();
  await expect(panel.getByText(secrets[2],{exact:true})).toHaveCount(0);
  await load.click();
  await expect(panel.getByRole("button",{name:"Rotate LoanHub status rehearsal",exact:true})).toBeDisabled();
  await expect(issue).toHaveCount(0);
  page.once("dialog",d=>d.accept());await panel.getByRole("button",{name:"Revoke LoanHub proposal rehearsal",exact:true}).click();
  await expect(panel.getByText("Credential revoked.",{exact:true})).toBeVisible();
  await page.getByLabel("Lending company",{exact:true}).selectOption(beta);
  await expect(panel).toHaveCount(0);
  expect(mutations).toBe(4);
});


test("PayFac certification readiness stays read only, scoped and fail closed",async({page})=>{
  const master="11111111-1111-4111-8111-111111111111",alpha="22222222-2222-4222-8222-222222222222",beta="33333333-3333-4333-8333-333333333333";
  const ma="44444444-4444-4444-8444-444444444444",aa="55555555-5555-4555-8555-555555555555",ba="66666666-6666-4666-8666-666666666666";
  const flags={bank_accounts_verified:false,provider_certified:false,payment_verified:false,settlement_verified:false,split_approved:false,bank_disbursement_approved:false,execution_authorized:false,dispatch_enabled:false,posting_enabled:false,live_enabled:false};
  const gates=[
    "bank_approved_payfac_submerchant_onboarding","verified_company_settlement_and_funding_accounts",
    "bank_approved_master_token_and_mandate_chain","authenticated_collection_outcomes_and_settlement_reports",
    "bank_approved_commission_settlement_arrangement","bank_approved_disbursement_rail_and_beneficiary_verification",
    "bank_certification_and_controlled_uat","production_activation_approval",
  ];
  const alphaPath="/admin/iveri/payfac/merchants/"+alpha+"/applications/"+aa+"/certification-readiness";
  const betaPath="/admin/iveri/payfac/merchants/"+beta+"/applications/"+ba+"/certification-readiness";
  const requests:string[]=[];
  let fault:"none"|"wrong-scope"|"unsafe"|"missing-gate"|"malformed"|"unavailable"="none";
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname,method=route.request().method();
    if(path.includes("/admin/iveri/payfac/"))requests.push(method+" "+path);
    if(path.endsWith("/auth/me"))return route.fulfill({json:{id:"admin",full_name:"Administrator",email:"admin@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/merchant-network/master"))return route.fulfill({json:{merchant_id:master,active:true}});
    if(path.endsWith("/admin/merchants"))return route.fulfill({json:[{id:master,name:"Master",status:"active"},{id:alpha,name:"Alpha",status:"active"},{id:beta,name:"Beta",status:"active"}]});
    if(path.endsWith("/admin/applications"))return route.fulfill({json:[
      {id:ma,merchant_id:master,name:"Master Test",environment:"test",status:"active"},
      {id:aa,merchant_id:alpha,name:"Alpha Test",environment:"test",status:"active"},
      {id:ba,merchant_id:beta,name:"Beta Test",environment:"test",status:"active"},
      {id:"77777777-7777-4777-8777-777777777777",merchant_id:beta,name:"Beta Live",environment:"live",status:"active"}
    ]});
    if(path.endsWith(alphaPath)||path.endsWith(betaPath)){
      expect(method).toBe("GET");
      if(fault==="unavailable")return route.fulfill({status:403,json:{detail:"Forbidden"}});
      const first=path.endsWith(alphaPath);
      const source={
        ...flags,schema_version:1,source:"internal_payfac_evidence_inventory",merchant_id:first?alpha:beta,
        application_id:fault==="wrong-scope"?(first?ba:aa):first?aa:ba,environment:"test",settlement_model:"provider_direct",
        release_decision:"no_go",checks:{tenant_contract:"local_reviewed",company_profile:first?"local_reviewed":"suspended",
          initial_master_profile:"local_current",recurring_mapping:first?"local_current":"blocked",commission_destination:"local_reviewed",commercial_agreement:"not_recorded"},
        unexpired_test_credentials:{"payments:collections:test":first?2:0,"payments:disbursements:test":1,"payments:disbursements:submit:test":0},
        historical_evidence:{installment_routes:first?123:456,loan_bindings:1,fee_quotes:1,synthetic_split_reports:1,disbursement_proposals:2,reviewed_disbursements:1,beneficiaries:1,reviewed_beneficiaries:1,offline_events:4},
        external_blockers:fault==="missing-gate"?gates.slice(0,-1):gates,
      };
      return route.fulfill({json:fault==="unsafe"?{...source,live_enabled:true}:fault==="malformed"?{...source,historical_evidence:{...source.historical_evidence,installment_routes:-1}}:source});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/payfac");
  await page.getByRole("tab",{name:"Certification readiness"}).click();
  await expect(page.getByRole("button",{name:"Load readiness inventory"})).toHaveCount(0);
  await page.getByLabel("Lending company",{exact:true}).selectOption(alpha);
  await page.getByLabel("Company test application").selectOption(aa);
  const panel=page.getByRole("region",{name:"PayFac certification readiness"});
  const load=panel.getByRole("button",{name:"Load readiness inventory"});
  const exportButton=panel.getByRole("button",{name:"Download redacted handoff JSON"});
  await expect(exportButton).toHaveCount(0);
  async function downloadReport(expectedRoutes:number) {
    const pending=page.waitForEvent("download");
    await exportButton.click();
    const download=await pending;
    expect(download.suggestedFilename()).toBe("ithutepay-payfac-certification-handoff.json");
    const file=await download.path();
    expect(file).not.toBeNull();
    const raw=await readFile(file!,"utf8");
    const report=JSON.parse(raw);
    expect(Object.keys(report).sort()).toEqual([
      "schema_version","source","snapshot_loaded_at","environment","settlement_model","release_decision","notice",
      "checks","unexpired_test_credentials","historical_evidence","external_requirements","controls",
    ].sort());
    expect(report).toMatchObject({schema_version:1,source:"ithutepay_internal_certification_handoff",
      environment:"test",settlement_model:"provider_direct",release_decision:"no_go",
      controls:flags,historical_evidence:{installment_routes:expectedRoutes}});
    expect(new Date(report.snapshot_loaded_at).toISOString()).toBe(report.snapshot_loaded_at);
    expect(report.external_requirements.map((r:{id:string})=>r.id)).toEqual(gates);
    for(const r of report.external_requirements) {
      expect(r.status).toBe("outstanding");
      expect(r.owner.length).toBeGreaterThan(0);
      expect(r.requested_evidence.length).toBeGreaterThan(0);
    }
    for(const id of [master,alpha,beta,ma,aa,ba])expect(raw).not.toContain(id);
    expect(raw).not.toContain("merchant_id");
    expect(raw).not.toContain("application_id");
    return report;
  }
  await expect(panel.getByText("NO GO · Production locked",{exact:true})).toBeVisible();
  await expect(page.getByRole("button",{name:"Load company profile"})).toHaveCount(0);
  await load.click();
  await expect(panel.getByRole("region",{name:"Historical sandbox evidence"}).getByText("123",{exact:true})).toBeVisible();
  await expect(panel.getByRole("region",{name:"Outstanding external requirements"}).getByRole("listitem")).toHaveCount(8);
  await expect(panel.getByText("Not recorded",{exact:true})).toBeVisible();
  const roadmap=panel.getByRole("region",{name:"Operational setup sequence"});
  await expect(roadmap.getByRole("listitem")).toHaveCount(6);
  await expect(roadmap.getByText("Recommended next check: Commercial agreement")).toBeVisible();
  const alphaReport=await downloadReport(123);
  expect(alphaReport.checks.company_profile).toBe("local_reviewed");
  expect(alphaReport.unexpired_test_credentials["payments:collections:test"]).toBe(2);
  for(const failure of ["wrong-scope","unsafe","missing-gate","malformed","unavailable"] as const){
    fault=failure;await load.click();
    await expect(panel.getByRole("alert")).toBeVisible();
    await expect(panel.getByRole("region",{name:"Historical sandbox evidence"})).toHaveCount(0);
    await expect(exportButton).toHaveCount(0);
    await expect(roadmap).toHaveCount(0);
    await expect(panel.getByText("NO GO · Production locked",{exact:true})).toBeVisible();
    fault="none";await load.click();
    await expect(panel.getByText("123",{exact:true})).toBeVisible();
  }
  await page.getByLabel("Lending company",{exact:true}).selectOption(beta);
  await expect(panel).toHaveCount(0);
  await expect(page.getByLabel("Company test application").locator("option")).toHaveText(["Choose test application","Beta Test"]);
  await page.getByLabel("Company test application").selectOption(ba);
  await expect(panel.getByText("123",{exact:true})).toHaveCount(0);
  await expect(exportButton).toHaveCount(0);
  await load.click();
  await expect(panel.getByText("456",{exact:true})).toBeVisible();
  await expect(panel.getByText("Suspended",{exact:true})).toBeVisible();
  await expect(panel.getByText("Blocked",{exact:true})).toBeVisible();
  await expect(roadmap.getByText("Recommended next check: Company profile")).toBeVisible();
  await expect(roadmap.getByText(/renewal cannot reactivate this company/)).toBeVisible();
  await expect(roadmap.getByRole("button",{name:"Open Company onboarding"})).toHaveCount(0);
  const betaReport=await downloadReport(456);
  expect(betaReport.checks.company_profile).toBe("suspended");
  expect(betaReport.unexpired_test_credentials["payments:collections:test"]).toBe(0);
  await roadmap.getByRole("button",{name:"Open Recurring collections"}).click();
  await expect(page.getByRole("tab",{name:"Recurring collections"})).toHaveAttribute("aria-selected","true");
  await expect(page.getByLabel("Company test application")).toHaveValue(ba);
  await expect(panel).toHaveCount(0);
  await page.getByRole("tab",{name:"Certification readiness"}).click();
  await expect(panel.getByText("456",{exact:true})).toHaveCount(0);
  await expect(exportButton).toHaveCount(0);
  await expect(panel.getByText("NO GO · Production locked",{exact:true})).toBeVisible();
  expect(requests.every(r=>r.startsWith("GET ")&&(r.endsWith(alphaPath)||r.endsWith(betaPath)))).toBe(true);
});


test("PayFac credential renewals preserve scoped identities, use exact versions and show archived history",async({page})=>{
  const id=(n:number)=>"10000000-0000-4000-8000-"+String(n).padStart(12,"0");
  const master=id(1),alpha=id(2),beta=id(3),ma=id(4),ra=id(5),aa=id(6),ba=id(7),borrower=id(8);
  const flags={source:"sandbox_rehearsal",bank_accounts_verified:false,provider_certified:false,dispatch_enabled:false,posting_enabled:false,execution_authorized:false,live_enabled:false};
  const company={...flags,application_id:aa,master_application_id:ma,master_profile_version:1,sub_id:"TEST-ALPHA",
    name:"Synthetic Alpha",city:"Maseru",region:"Maseru",postal_code:"100",address:"Synthetic Street",category_code:"5311",
    settlement_reference:id(9),funding_reference:id(10),settlement_model:"provider_direct",state:"reviewed"};
  const companyPath="/admin/iveri/payfac/merchants/"+alpha+"/applications/"+aa;
  const paths={company:companyPath,recurring:companyPath+"/recurring-mapping",commission:"/admin/iveri/payfac/merchants/"+master+"/applications/"+ma+"/commission-destination",beneficiary:companyPath+"/beneficiaries/"+borrower};
  type Kind=keyof typeof paths;
  const versions:Record<Kind,number>={company:1,recurring:1,commission:1,beneficiary:1};
  const states:Record<Kind,string>={company:"reviewed",recurring:"reviewed",commission:"reviewed",beneficiary:"reviewed"};
  const posts:string[]=[];
  function record(k:Kind,v=versions[k],state=states[k]){
    const currentCompany={...company,master_profile_version:versions.company,state:states.company};
    if(k==="company")return {...company,master_profile_version:v,state};
    if(k==="recurring")return {...currentCompany,initial_application_id:ma,initial_profile_version:versions.company,recurring_application_id:ra,recurring_profile_version:v,mapping_state:state};
    if(k==="commission")return {...flags,master_application_id:ma,master_profile_version:v,account_reference:id(11),state,split_approved:false};
    return {...flags,application_id:aa,master_application_id:ma,master_profile_version:v,borrower_reference:borrower,account_reference:id(12),funding_reference:id(10),sub_id:"TEST-ALPHA",state,beneficiary_verified:false};
  }
  let unsafe=false;
  await page.route("**/api/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname.replace(/^\/api\/v1/, "");
    if(path.endsWith("/auth/me"))return route.fulfill({json:{id:id(20),role:"platform_super_admin",full_name:"Administrator",email:"admin@example.invalid"}});
    if(path.endsWith("/admin/merchant-network/master"))return route.fulfill({json:{merchant_id:master,active:true}});
    if(path.endsWith("/admin/merchants"))return route.fulfill({json:[{id:master,name:"Master",status:"active"},{id:alpha,name:"Alpha",status:"active"},{id:beta,name:"Beta",status:"active"}]});
    if(path.endsWith("/admin/applications"))return route.fulfill({json:[{id:ma,merchant_id:master,name:"Master Test",environment:"test",status:"active"},{id:ra,merchant_id:master,name:"Recurring Test",environment:"test",status:"active"},{id:aa,merchant_id:alpha,name:"Alpha Test",environment:"test",status:"active"},{id:ba,merchant_id:beta,name:"Beta Test",environment:"test",status:"active"}]});
    if(path.endsWith("/environment-profiles/sandbox")){
      expect([ma,ra].some(a=>path.includes("/merchants/"+master+"/applications/"+a+"/"))).toBe(true);
      return route.fulfill({json:{environment:"sandbox",provider_mode:"Test",state:"staged",configuration_valid:true,version:2,provider_certified:false,dispatch_enabled:false,posting_enabled:false,live_enabled:unsafe}});
    }
    const k=(Object.keys(paths) as Kind[]).find(k=>[paths[k],paths[k]+"/history",paths[k]+"/renew",paths[k]+"/review"].includes(path));
    if(k){
      const key=k==="recurring"?"expected_recurring_profile_version":"expected_master_profile_version";
      if(path.endsWith("/history")){
        const historical=k==="recurring"?{recurring_application_id:ra,recurring_profile_version:1,mapping_state:"reviewed"}:record(k,1,"reviewed");
        return route.fulfill({json:{...flags,[k==="commission"?"master_application_id":"application_id"]:k==="commission"?ma:aa,
          ...(k==="beneficiary"?{borrower_reference:borrower}:{}),history:versions[k]===1?[]:[{...historical,replacement_profile_version:2,proposed_by:id(20),reviewed_by:id(21),superseded_by:id(22),original_created_at:"2026-01-01T00:00:00",original_updated_at:"2026-01-02T00:00:00"}],next_before_version:null}});
      }
      if(route.request().method()==="POST"){
        if(path.endsWith("/renew")){expect(route.request().postDataJSON()).toEqual({expected_previous_version:1,[key]:2});versions[k]=2;states[k]="pending";posts.push(k+":renew");}
        else {expect(path.endsWith("/review")).toBe(true);expect(route.request().postDataJSON()).toEqual({[key]:2});states[k]="reviewed";posts.push(k+":review");}
      }
      return route.fulfill({json:record(k)});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/payfac");
  await page.getByLabel("Lending company",{exact:true}).selectOption(alpha);
  await page.getByLabel("Company test application").selectOption(aa);
  await page.getByRole("tab",{name:"Credential renewals"}).click();
  const panel=page.getByRole("region",{name:"Credential renewal administration"});
  for(const k of ["company","recurring","commission","beneficiary"] as const){
    await panel.getByLabel("Renewal record").selectOption(k);
    if(k==="commission")await panel.getByLabel("Renewal master application").selectOption(ma);
    if(k==="beneficiary")await panel.getByLabel("Renewal synthetic borrower UUID").fill(borrower);
    await panel.getByRole("button",{name:"Load renewal record"}).click();
    await expect(panel.getByText("Bound version: 1 · Current staged version: 2")).toBeVisible();
    const renew=panel.getByRole("button",{name:"Stage renewal"}),review=panel.getByRole("button",{name:"Independently review version"});
    await expect(renew).toBeDisabled();await expect(review).toBeDisabled();
    await panel.getByRole("checkbox").check();await renew.click();
    await expect(panel.getByText("Replacement staged. Independent review is required.")).toBeVisible();
    await expect(panel.getByText("Version 1 → 2 · reviewed")).toBeVisible();
    await expect(renew).toBeDisabled();await expect(review).toBeDisabled();
    await panel.getByRole("checkbox").check();await review.click();
    await expect(panel.getByText("Independent sandbox review recorded.")).toBeVisible();
    await expect(review).toBeDisabled();
  }
  expect(posts).toEqual(["company:renew","company:review","recurring:renew","recurring:review","commission:renew","commission:review","beneficiary:renew","beneficiary:review"]);
  unsafe=true;
  await panel.getByRole("button",{name:"Load renewal record"}).click();
  await expect(panel.getByText("Bound version: 2 · Current staged version: Unavailable")).toBeVisible();
  await expect(panel.getByRole("button",{name:"Stage renewal"})).toBeDisabled();
  await page.getByLabel("Lending company",{exact:true}).selectOption(beta);
  await expect(panel.getByText("Archived credential versions")).toHaveCount(0);
  expect(posts).toHaveLength(8);
});

test("PayFac recurring mapping administration checks distinct master roles and fails closed",async({page})=>{
  const id=(n:number)=>"20000000-0000-4000-8000-"+String(n).padStart(12,"0");
  const master=id(1),alpha=id(2),beta=id(3),initial=id(4),recurring=id(5),aa=id(6),ba=id(7),live=id(8);
  const flags={source:"sandbox_rehearsal",bank_accounts_verified:false,provider_certified:false,dispatch_enabled:false,posting_enabled:false,execution_authorized:false,live_enabled:false};
  const profile={...flags,application_id:aa,master_application_id:initial,master_profile_version:1,sub_id:"TEST-ALPHA",name:"Synthetic Alpha",city:"Maseru",region:"Maseru",postal_code:"100",address:"Synthetic Street",category_code:"5311",settlement_reference:id(9),funding_reference:id(10),settlement_model:"provider_direct",state:"reviewed"};
  const path="/admin/iveri/payfac/merchants/"+alpha+"/applications/"+aa;
  const betaPath="/admin/iveri/payfac/merchants/"+beta+"/applications/"+ba;
  const mappingPath=path+"/recurring-mapping";
  let mappingState="",recurringVersion=2,reviewAllowed=false,unsafePreview=false;
  const posts:string[]=[];
  const mapping=()=>({...profile,initial_application_id:initial,initial_profile_version:1,recurring_application_id:recurring,recurring_profile_version:2,mapping_state:mappingState});
  await page.route("**/api/v1/**",async route=>{
    const p=new URL(route.request().url()).pathname.replace(/^\/api\/v1/,"");
    if(p.endsWith("/auth/me"))return route.fulfill({json:{id:id(20),role:"platform_super_admin",full_name:"Administrator",email:"admin@example.invalid"}});
    if(p.endsWith("/admin/merchant-network/master"))return route.fulfill({json:{merchant_id:master,active:true}});
    if(p.endsWith("/admin/merchants"))return route.fulfill({json:[{id:master,name:"Master",status:"active"},{id:alpha,name:"Alpha",status:"active"},{id:beta,name:"Beta",status:"active"}]});
    if(p.endsWith("/admin/applications"))return route.fulfill({json:[{id:initial,merchant_id:master,name:"Initial",environment:"test",status:"active"},{id:recurring,merchant_id:master,name:"Recurring",environment:"test",status:"active"},{id:live,merchant_id:master,name:"Live",environment:"live",status:"active"},{id:aa,merchant_id:alpha,name:"Alpha Test",environment:"test",status:"active"},{id:ba,merchant_id:beta,name:"Beta Test",environment:"test",status:"active"}]});
    if(p.endsWith("/environment-profiles/sandbox")){
      expect(p.includes("/merchants/"+master+"/applications/")).toBe(true);
      const isInitial=p.includes("/applications/"+initial+"/");
      expect(isInitial||p.includes("/applications/"+recurring+"/")).toBe(true);
      return route.fulfill({json:{environment:"sandbox",provider_mode:"Test",state:"staged",configuration_valid:true,currency:"LSL",products:[isInitial?"collections":"recurring"],version:isInitial?1:recurringVersion,provider_certified:false,dispatch_enabled:false,posting_enabled:false,live_enabled:false}});
    }
    if(p===path)return route.fulfill({json:profile});
    if(p===betaPath)return route.fulfill({json:{...profile,application_id:ba,sub_id:"TEST-BETA",name:"Synthetic Beta"}});
    if(p===betaPath+"/recurring-mapping")return route.fulfill({status:404,json:{}});
    if(p===mappingPath){
      if(route.request().method()==="POST"){
        expect(route.request().postDataJSON()).toEqual({recurring_application_id:recurring,expected_recurring_profile_version:2});
        posts.push("propose");mappingState="pending";
        return route.fulfill({status:201,json:mapping()});
      }
      return route.fulfill(mappingState?{json:mapping()}:{status:404,json:{}});
    }
    if(p===mappingPath+"/review"){
      expect(route.request().method()).toBe("POST");expect(route.request().postDataJSON()).toEqual({expected_recurring_profile_version:2});
      posts.push("review");
      if(!reviewAllowed)return route.fulfill({status:409,json:{}});
      mappingState="reviewed";return route.fulfill({json:mapping()});
    }
    if(p===mappingPath+"/route-preview"){
      expect(route.request().method()).toBe("GET");
      return route.fulfill({json:{...mapping(),provider_mode:"Test",merchant_fields:{MerchantSubID:unsafePreview?"TEST-BETA":"TEST-ALPHA",MerchantName:profile.name,MerchantCity:profile.city,MerchantRegion:profile.region,MerchantPostalCode:profile.postal_code,MerchantAddress:profile.address,MerchantCategoryCode:profile.category_code}}});
    }
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/payfac");
  await page.getByLabel("Lending company",{exact:true}).selectOption(alpha);
  await page.getByLabel("Company test application").selectOption(aa);
  await page.getByRole("tab",{name:"Recurring collections"}).click();
  const panel=page.getByRole("region",{name:"Recurring collection administration"});
  const load=panel.getByRole("button",{name:"Load recurring mapping"}),propose=panel.getByRole("button",{name:"Propose recurring mapping"}),review=panel.getByRole("button",{name:"Review recurring mapping"}),preview=panel.getByRole("button",{name:"Preview recurring route"});
  await load.click();
  const select=panel.getByLabel("Recurring master test application");
  await expect(select.locator("option")).toHaveText(["Choose recurring test application","Recurring"]);
  await select.selectOption(recurring);
  await expect(propose).toBeDisabled();
  await panel.getByRole("button",{name:"Check recurring credentials"}).click();
  await expect(panel.getByText("Checked recurring credential version: 2")).toBeVisible();
  await expect(propose).toBeDisabled();
  await panel.getByRole("checkbox").check();await propose.click();
  await expect(panel.getByRole("heading",{name:"Recurring mapping · pending"})).toBeVisible();
  await expect(preview).toHaveCount(0);
  await panel.getByRole("checkbox").check();await review.click();
  await expect(panel.getByText(/Request unavailable, changed or unsafe/)).toBeVisible();
  reviewAllowed=true;await load.click();
  await expect(review).toBeDisabled();await panel.getByRole("checkbox").check();await review.click();
  await expect(panel.getByRole("heading",{name:"Recurring mapping · reviewed"})).toBeVisible();
  await preview.click();
  await expect(panel.getByRole("heading",{name:"Recurring test routing descriptors"})).toBeVisible();
  unsafePreview=true;await preview.click();
  await expect(panel.getByText(/Request unavailable, changed or unsafe/)).toBeVisible();
  await expect(panel.getByRole("heading",{name:"Recurring test routing descriptors"})).toHaveCount(0);
  recurringVersion=3;await load.click();
  await expect(panel.getByText("Recurring bound version: 2 · Current staged version: 3")).toBeVisible();
  await expect(preview).toBeDisabled();
  await page.getByLabel("Lending company",{exact:true}).selectOption(beta);
  await page.getByLabel("Company test application").selectOption(ba);
  await expect(panel.getByText(/TEST-ALPHA/)).toHaveCount(0);
  await load.click();
  await expect(panel.getByText("Company: TEST-BETA · reviewed")).toBeVisible();
  expect(posts).toEqual(["propose","review","review"]);
});

test("test IDs stay hidden while awaiting a certificate and are reused on completion", async ({ page }) => {
  const app = "22222222-2222-4222-8222-222222222222";
  const certificate = "11111111-1111-4111-8111-111111111111";
  const writes: Record<string, unknown>[] = [];
  const unexpected: string[] = [];
  await page.route("**/api/v1/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/auth/me")) return route.fulfill({json:{
      id:"fixture-admin", full_name:"Fixture", email:"test@example.invalid", role:"platform_super_admin", is_active:true
    }});
    if (path.endsWith("/admin/merchants")) return route.fulfill({json:[{id:"m1",name:"Test merchant",status:"active"}]});
    if (path.endsWith("/admin/applications")) return route.fulfill({json:[
      {id:"a1", merchant_id:"m1", name:"Test app", environment:"test", status:"active"},
      {id:"a2", merchant_id:"m1", name:"Live app", environment:"live", status:"active"}
    ]});
    const sandbox = path.endsWith("/merchants/m1/applications/a1/environment-profiles/sandbox");
    if (sandbox || path.endsWith("/merchants/m1/applications/a2/environment-profiles/production")) {
      if (request.method() === "PUT") writes.push(request.postDataJSON());
      const version = sandbox ? writes.length : 0;
      const staged = version === 2;
      const checks = ["dedicated_encryption_key","staged_profile","scope_bound_envelope","credential_format",
        "requested_products","callback_registration","three_ds_return_registration","reporting_configuration","transaction_limit"];
      const external = ["gateway_https_transport","provider_credential_authentication","environment_assignment",
        "currency_and_product_permissions","callback_authentication","three_ds_policy","reporting_access",
        "acquirer_certification","production_release_approval"];
      return route.fulfill({json:{
        assessment_schema:1, activation_decision:"no_go", authentication_verified:false, network_verified:false,
        local_checks:Object.fromEntries(checks.map((key,i)=>[key, i===0 || (i===2 && version>0) || (i<4 && staged) ? "pass":"blocked"])),
        external_checks:Object.fromEntries(external.map(key=>[key,"unverified"])),
        environment:sandbox?"sandbox":"production", provider_mode:sandbox?"Test":"Live",
        gateway:"https://portal.nedsecure.co.za", version,
        state:staged?"staged":version?"certificate_pending":"not_configured", configuration_valid:staged,
        authentication:staged?"legacy":null, currency:staged?"LSL":null, products:[], reporting_configured:false,
        callback_configured:false, three_ds_return_configured:false, limit_configured:false, provider_certified:false,
        dispatch_enabled:false, posting_enabled:false, live_enabled:false
      }});
    }
    if (path.includes("/admin/iveri/")) unexpected.push(path);
    return route.fulfill({json:[]});
  });

  await page.goto("/dashboard/providers/iveri/environment-profiles");
  const panel = page.getByRole("region",{name:"Sandbox configuration"});
  await panel.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await panel.getByLabel("Internal test application").selectOption("a1");
  await panel.getByRole("button",{name:"Load profile status"}).click();
  await panel.getByRole("button",{name:"Save test IDs first"}).click();
  await panel.getByLabel("iVeri Test Application ID").fill(app);
  await panel.getByLabel("User Group Number").fill("0000123456");
  await panel.getByRole("button",{name:"Save encrypted test IDs"}).click();
  expect(writes).toHaveLength(0);
  await panel.getByRole("checkbox",{name:/I checked/}).check();
  await panel.getByRole("button",{name:"Save encrypted test IDs"}).click();
  await expect(panel.getByRole("heading",{name:"Waiting for certificate"})).toBeVisible();
  expect(writes).toEqual([{expected_version:0, test_application_id:app, user_group:"0000123456", confirm_test_application:true}]);
  await panel.getByRole("button",{name:"Load profile status"}).click();
  await expect(panel.getByText("Configuration status loaded.")).toBeVisible();
  await expect(panel.locator('input[name="providerApplication"],input[name="testApplication"],input[name="testUserGroup"]')).toHaveCount(0);
  await panel.getByRole("tab",{name:"Gateway diagnostics"}).click();
  await expect(panel.getByRole("button",{name:"Rehearse sandbox authentication"})).toBeDisabled();
  await panel.getByRole("tab",{name:"Credentials & settings"}).click();
  await panel.getByLabel("Certificate ID",{exact:true}).fill(certificate);
  await panel.getByRole("combobox",{name:"Authentication", exact:true}).selectOption("legacy");
  await panel.getByRole("button",{name:"Complete encrypted sandbox profile"}).click();
  await expect(panel.getByText("Encrypted profile staged. No transactions authorized.")).toBeVisible();
  expect(writes[1]).toMatchObject({expected_version:1, certificate_id:certificate, use_saved_test_ids:true});
  expect(writes[1]).not.toHaveProperty("provider_application_id");
  expect(writes[1]).not.toHaveProperty("user_group");
  await page.getByRole("tab",{name:"Production / Live"}).click();
  const live = page.getByRole("region",{name:"Production configuration"});
  await live.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await live.getByLabel("Internal live application").selectOption("a2");
  await live.getByRole("button",{name:"Load profile status"}).click();
  await expect(live.getByLabel("Certificate ID",{exact:true})).toBeVisible();
  await expect(live.getByRole("button",{name:"Save test IDs first"})).toHaveCount(0);
  expect(writes).toHaveLength(2);
  expect(unexpected).toEqual([]);
});

test("saved authentication stays distinct from unsaved replacement and gateway errors remain diagnostic only",async({page})=>{
  const mutations:string[]=[];
  let invalidCode=false;
  page.on("dialog",dialog=>dialog.accept());
  await page.route("**/api/v1/**",async route=>{
    const request=route.request();
    const path=new URL(request.url()).pathname;
    if(path.endsWith("/auth/me"))return route.fulfill({json:{id:"fixture-admin",full_name:"Fixture",email:"fixture@example.invalid",role:"platform_super_admin",is_active:true}});
    if(path.endsWith("/admin/merchants"))return route.fulfill({json:[{id:"m1",name:"Fixture",status:"active"}]});
    if(path.endsWith("/admin/applications"))return route.fulfill({json:[
      {id:"a1",merchant_id:"m1",name:"Legacy test",environment:"test",status:"active"},
      {id:"a2",merchant_id:"m1",name:"Digest test",environment:"test",status:"active"}
    ]});
    if(path.endsWith("/environment-profiles/sandbox")&&request.method()==="GET")return route.fulfill({json:{
      assessment_schema:1,activation_decision:"no_go",authentication_verified:false,network_verified:false,
      sandbox_tokenization_enabled:true,local_checks:Object.fromEntries(["dedicated_encryption_key","staged_profile","scope_bound_envelope","credential_format","requested_products","callback_registration","three_ds_return_registration","reporting_configuration","transaction_limit"].map(k=>[k,"pass"])),
      external_checks:Object.fromEntries(["gateway_https_transport","provider_credential_authentication","environment_assignment","currency_and_product_permissions","callback_authentication","three_ds_policy","reporting_access","acquirer_certification","production_release_approval"].map(k=>[k,"unverified"])),
      environment:"sandbox",provider_mode:"Test",gateway:"https://portal.nedsecure.co.za",version:2,state:"staged",
      configuration_valid:true,authentication:path.includes("/applications/a1/")?"legacy":"digest",currency:"LSL",
      products:["collections"],reporting_configured:false,callback_configured:false,three_ds_return_configured:false,
      limit_configured:true,provider_certified:false,dispatch_enabled:false,posting_enabled:false,live_enabled:false}});
    if(path.endsWith("/tokenization-test")&&request.method()==="POST"){
      mutations.push(path);expect(path).toContain("/applications/a1/");
      expect(request.postDataJSON()).toMatchObject({expected_version:2,expiry:"1229",retain_test_token:false});
      return route.fulfill({json:{schema_version:1,source:"sandbox_tokenization_test",environment:"sandbox",profile_version:2,
        command:"PANToken",authentication:"legacy",outcome:"uncorrelated_gateway_error",http_status:200,
        provider_code:invalidCode?"private-sentinel":"255",token_reported:false,token_retained:false,
        retention_status:"not_requested",retained_token_id:null,authentication_verified:false,provider_certified:false,
        payment_authorized:false,execution_authorized:false,dispatch_enabled:false,posting_enabled:false,live_enabled:false,
        audit_id:"fixture-audit",observed_at:"2026-12-12T09:00:00Z"}});
    }
    if(path.includes("/admin/iveri/")&&request.method()!=="GET")throw new Error("Unexpected mutation "+path);
    return route.fulfill({json:[]});
  });
  await page.goto("/dashboard/providers/iveri/environment-profiles");
  const panel=page.getByRole("region",{name:"Sandbox configuration"});
  const scope=panel.getByLabel("Internal test application");
  const authentication=panel.getByRole("combobox",{name:"Authentication",exact:true});
  const load=panel.getByRole("button",{name:"Load profile status"});
  await panel.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await scope.selectOption("a1");await load.click();
  await expect(panel.getByRole("heading",{name:"Saved authentication: Legacy"})).toBeVisible();
  await expect(authentication).toHaveValue("legacy");
  await expect(panel.getByLabel("Certificate ID",{exact:true})).toHaveValue("");
  await expect(panel.getByLabel("iVeri application ID",{exact:true})).toHaveValue("");
  await expect(panel.getByLabel("Digest secret")).toHaveCount(0);
  await authentication.selectOption("digest");
  await expect(panel.getByRole("heading",{name:"Saved authentication: Legacy"})).toBeVisible();
  await expect(panel.getByText(/replacement authentication differs from the saved profile/)).toBeVisible();
  await expect(panel.getByLabel("Digest secret")).toBeVisible();
  await panel.getByLabel("Digest secret").fill("synthetic-unsaved-secret");
  await load.click();
  await expect(authentication).toHaveValue("legacy");
  await expect(panel.getByLabel("Digest secret")).toHaveCount(0);
  await panel.getByRole("tab",{name:"Gateway diagnostics"}).click();
  await expect(panel.getByRole("region",{name:"Authentication troubleshooting"})).toBeVisible();
  await panel.getByRole("tab",{name:"Transaction tests"}).click();
  await panel.getByLabel("Approved test expiry").fill("1229");
  await panel.getByRole("button",{name:"Run approved PANToken test"}).click();
  await expect(panel.getByText("uncorrelated gateway error · HTTP 200 · Provider code 255")).toBeVisible();
  await expect(panel.getByText(/no correlated enquiry was returned/)).toBeVisible();
  await expect(panel.getByText(/No token retained. No payment verified or authorized/)).toBeVisible();
  invalidCode=true;
  await panel.getByRole("button",{name:"Run approved PANToken test"}).click();
  await expect(panel.getByText(/Unexpected tokenization evidence/)).toBeVisible();
  await expect(panel.getByText("private-sentinel")).toHaveCount(0);
  await expect(panel.getByText(/Provider code 255/)).toHaveCount(0);
  await panel.getByRole("tab",{name:"Credentials & settings"}).click();
  await scope.selectOption("a2");
  await expect(panel.getByRole("heading",{name:"Saved authentication: Legacy"})).toHaveCount(0);
  await load.click();
  await expect(panel.getByRole("heading",{name:"Saved authentication: Digest"})).toBeVisible();
  await expect(authentication).toHaveValue("digest");
  await expect(panel.getByLabel("Digest secret")).toHaveValue("");
  await panel.getByRole("tab",{name:"Transaction tests"}).click();
  await expect(panel.getByRole("button",{name:"Run approved PANToken test"})).toBeDisabled();
  expect(mutations).toHaveLength(2);
});
