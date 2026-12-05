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
  await production.getByLabel("Merchant",{exact:true}).selectOption("m1");
  await expect(production.getByLabel("Internal live application").locator("option")).toHaveText(["Choose live application","First live"]);
  await expect(production.getByRole("button",{name:"Load profile status"})).toBeDisabled();
});
