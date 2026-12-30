import { createHmac } from "node:crypto";
import { expect, test } from "@playwright/test";
import { checkPage, ownAddress, PASSWORD, signUp, unique, watch } from "./helpers";

/** What an authenticator app does with the key: RFC 6238, written again so the server is not marking its own work. */
function appCode(secret: string, stepsAhead = 0): string {
  const bits = [...secret].map((c) => "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567".indexOf(c).toString(2).padStart(5, "0")).join("");
  const key = Buffer.from(bits.match(/.{8}/g)!.map((byte) => parseInt(byte, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000) + stepsAhead));
  const mac = createHmac("sha1", key).update(counter).digest();
  const number = mac.readUInt32BE(mac[mac.length - 1] & 0x0f) & 0x7fffffff;
  return String(number % 1_000_000).padStart(6, "0");
}

test("two-step login guards the account, and the account can be deleted", async ({ page }) => {
  const problems: string[] = [];
  watch(page, problems);
  const email = unique("careful");
  await signUp(page, email);

  await page.getByRole("link", { name: "Account" }).click();
  const card = page.locator("section", { has: page.getByRole("heading", { name: "Two-step login" }) });
  await card.getByLabel("Your password").fill(PASSWORD);
  await card.getByRole("button", { name: "Set up" }).click();
  await expect(card.getByRole("img", { name: "QR code for your authenticator app" })).toBeVisible();
  const secret = (await card.getByTestId("setup-key").textContent())!;
  await checkPage(page, "two-step-setup");

  await card.getByLabel("Two-step code").fill(appCode(secret));
  await card.getByRole("button", { name: "Turn on" }).click();
  await expect(card.getByRole("list", { name: "Backup codes" }).getByRole("listitem")).toHaveCount(8);
  const backup = (await card.getByRole("listitem").first().textContent())!;
  await checkPage(page, "two-step-backup-codes");
  await card.getByRole("button", { name: "I saved them" }).click();
  await expect(card.getByText("Backup codes left: 8.")).toBeVisible();

  // Signing in again: the password alone is no longer enough.
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await expect(page.locator('input[name="cf-turnstile-response"]')).toHaveValue(/.+/, { timeout: 30_000 });
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByLabel("Two-step code")).toBeFocused();
  await checkPage(page, "two-step-sign-in");
  await page.getByLabel("Two-step code").fill(backup);
  await expect(page.locator('input[name="cf-turnstile-response"]')).toHaveValue(/.+/, { timeout: 30_000 });
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Hello, Asha" })).toBeVisible();

  // Deleting asks for everything again.
  await page.getByRole("link", { name: "Account" }).click();
  await expect(card.getByText("Backup codes left: 7.")).toBeVisible();
  await page.getByRole("button", { name: "Delete the business" }).click();
  const data = page.locator("section", { has: page.getByRole("heading", { name: "Your data" }) });
  await data.getByLabel("Your password").fill(PASSWORD);
  await data.getByLabel("Two-step code").fill(appCode(secret, 1));
  await data.getByLabel("Type the business name").fill("Wrong name");
  await data.getByRole("button", { name: "Delete for good" }).click();
  await expect(data.getByText("Type the business name exactly")).toBeVisible();
  await checkPage(page, "delete");
  await data.getByLabel("Type the business name").fill("Lotus Skincare");
  await data.getByLabel("Two-step code").fill(await nextCode(secret));
  await data.getByRole("button", { name: "Delete for good" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();

  await page.reload();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  expect(problems).toEqual([]);
});

/** A code from a later 30 seconds than any used so far: a code works only once. */
async function nextCode(secret: string): Promise<string> {
  await new Promise((done) => setTimeout(done, 30_000 - (Date.now() % 30_000) + 500));
  return appCode(secret, 1);
}

test("the privacy page is open to anyone", async ({ page }) => {
  const problems: string[] = [];
  watch(page, problems);
  await ownAddress(page);
  await page.goto("/login");
  await page.getByRole("link", { name: "Privacy" }).click();
  await expect(page.getByRole("heading", { name: "Privacy", level: 1 })).toBeVisible();
  await expect(page.getByText(/then to Groq to be turned into text/)).toBeVisible();
  await checkPage(page, "privacy");
  expect(problems).toEqual([]);
});
