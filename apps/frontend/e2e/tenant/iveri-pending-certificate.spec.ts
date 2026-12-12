import { expect, test } from "@playwright/test";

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
  await panel.getByLabel("Authentication",{exact:true}).selectOption("legacy");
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
