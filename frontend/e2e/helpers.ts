import AxeBuilder from "@axe-core/playwright";
import { type Browser, expect, type Page } from "@playwright/test";

export const PASSWORD = `Test-passphrase-${Date.now()}`;
export const unique = (name: string) => `${name}.${Date.now()}.${Math.floor(Math.random() * 1e6)}@example.com`;

/**
 * The server limits sign-ups and requests from one address, and a test run is one address. Each page
 * gets its own, the way a proxy would report it. The limits themselves are covered by backend tests.
 */
export async function ownAddress(page: Page) {
  const address = `10.${Math.floor(Math.random() * 255)}.${Math.floor(Math.random() * 255)}.1`;
  await page.route("**/api/**", (route) =>
    route.continue({ headers: { ...route.request().headers(), "x-forwarded-for": address } }),
  );
}

/** Fails the test on script errors or anything the Content Security Policy blocked. */
export function watch(page: Page, problems: string[]) {
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (message) => {
    const text = message.text();
    const ours = !message.location().url.includes("challenges.cloudflare.com");
    if (ours && /Content Security Policy|Refused to/.test(text)) problems.push(text);
  });
}

export async function open(browser: Browser, problems: string[]) {
  const context = await browser.newContext();
  const page = await context.newPage();
  watch(page, problems);
  await ownAddress(page);
  return page;
}

export async function signUp(page: Page, email: string, business = "Lotus Skincare") {
  await ownAddress(page);
  await page.goto("/signup");
  await page.getByLabel("Business name").fill(business);
  await page.getByLabel("Your name").fill("Asha");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  // The human check has to hand over its token first.
  await expect(page.locator('input[name="cf-turnstile-response"]')).toHaveValue(/.+/, { timeout: 30_000 });
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page.getByRole("heading", { name: "Hello, Asha" })).toBeVisible();
}

export async function checkPage(page: Page, label: string, widths = [320, 360, 768, 1280]) {
  for (const width of widths) {
    await page.setViewportSize({ width, height: 800 });
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow, `${label} scrolls sideways at ${width}px`).toBeLessThanOrEqual(0);
    await page.screenshot({ path: `test-results/screens/${label}-${width}.png`, fullPage: true });
  }
  const axe = await new AxeBuilder({ page }).exclude("iframe").analyze();
  expect(
    axe.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(", ")}`),
    `${label} accessibility`,
  ).toEqual([]);
}
