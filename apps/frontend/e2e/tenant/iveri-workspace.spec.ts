import { expect, test } from "@playwright/test";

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
