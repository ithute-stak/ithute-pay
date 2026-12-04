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
