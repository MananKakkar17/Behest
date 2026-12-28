import { expect, test } from "@playwright/test";
import { checkPage, open, PASSWORD, signUp, unique, watch } from "./helpers";

test("founder sets up a workspace, a member joins, and access is enforced", async ({ browser }) => {
  const problems: string[] = [];
  const founder = await open(browser, problems);
  await signUp(founder, unique("founder"));
  await checkPage(founder, "home");

  await founder.getByRole("link", { name: "Team", exact: true }).click();
  const memberEmail = unique("member");
  await founder.getByLabel("Email").fill(memberEmail);
  await founder.getByRole("button", { name: "Create invitation link" }).click();
  const link = (await founder.getByTestId("invite-link").textContent())!;
  expect(link).toContain("/invite#");
  await checkPage(founder, "team-founder");

  const member = await open(browser, problems);
  await member.goto(link);
  await expect(member.getByRole("heading", { name: "Join Lotus Skincare" })).toBeVisible();
  await checkPage(member, "invite");
  await member.getByLabel("Your name").fill("Ravi");
  await member.getByLabel("Choose a password").fill(PASSWORD);
  await member.getByRole("button", { name: "Join workspace" }).click();
  await expect(member.getByRole("heading", { name: "Hello, Ravi" })).toBeVisible();

  // A member has no activity screen, no invite form, and the server agrees.
  await expect(member.getByRole("link", { name: "Activity" })).toHaveCount(0);
  await member.goto("/activity");
  await expect(member).toHaveURL(/\/$/);
  await member.goto("/team");
  await expect(member.getByRole("button", { name: "Create invitation link" })).toHaveCount(0);
  expect((await member.request.get("/api/audit")).status()).toBe(403);

  await founder.reload();
  await founder.getByRole("button", { name: "Deactivate" }).click();
  await founder.getByRole("dialog").getByRole("button", { name: "Deactivate" }).click();
  await expect(founder.getByText("(deactivated)")).toBeVisible();
  await member.reload();
  await expect(member.getByRole("heading", { name: "Sign in" })).toBeVisible();

  await founder.getByRole("link", { name: "Activity" }).click();
  await expect(founder.getByText("Changed access for")).toBeVisible();
  await checkPage(founder, "activity");
  await founder.getByRole("link", { name: "Account" }).click();
  await checkPage(founder, "account");
  await founder.getByRole("button", { name: "Sign out" }).click();
  await expect(founder.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await founder.goBack();
  await expect(founder.getByRole("heading", { name: "Sign in" })).toBeVisible();
  expect(problems).toEqual([]);
});

test("sign-in screens: accessible, safe headers, plain error, cookie hidden from scripts", async ({ page, context }) => {
  const problems: string[] = [];
  watch(page, problems);
  const response = await page.goto("/login");
  const headers = response!.headers();
  expect(headers["content-security-policy"]).toContain("frame-ancestors 'none'");
  expect(headers["strict-transport-security"]).toBeTruthy();
  await checkPage(page, "login");
  // The human check picks its size when it loads, so load the page at each extreme.
  for (const [label, widths] of [["signup-narrow", [320]], ["signup", [1280, 768, 360]]] as const) {
    await page.setViewportSize({ width: widths[0], height: 800 });
    await page.goto("/signup");
    await expect(page.locator('input[name="cf-turnstile-response"]')).toHaveValue(/.+/, { timeout: 30_000 });
    await checkPage(page, label, [...widths]);
  }

  const email = unique("locked");
  await signUp(page, email);
  const [cookie] = await context.cookies();
  expect(cookie).toMatchObject({ name: "__Host-behest_session", httpOnly: true, secure: true, sameSite: "Lax" });
  expect(await page.evaluate(() => document.cookie)).not.toContain("behest");

  await page.getByRole("button", { name: "Sign out" }).click();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("definitely-not-it");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toHaveText("Wrong email or password");
  expect(problems).toEqual([]);
});

test("markup typed into a name is shown as text, never run", async ({ page }) => {
  const attack = '<img src=x onerror="window.pwned=1">';
  await signUp(page, unique("xss"), attack);
  await expect(page.getByText(attack)).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { pwned?: number }).pwned)).toBeUndefined();
});

test("the keyboard reaches the form with a visible focus ring", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").waitFor();
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("Email")).toBeFocused();
  const outline = await page.getByLabel("Email").evaluate((el) => getComputedStyle(el).outlineStyle);
  expect(outline).toBe("solid");
});
