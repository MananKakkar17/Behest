import { expect, test } from "@playwright/test";
import { checkPage, signUp, unique, watch } from "./helpers";

// The browser supplies a beeping pretend microphone, so the real recording and conversion code runs.
test.use({
  permissions: ["microphone"],
  launchOptions: { args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"] },
});

test("a spoken command becomes cards", async ({ page }) => {
  const problems: string[] = [];
  watch(page, problems);
  await signUp(page, unique("voice"));
  const sent: string[] = [];
  page.on("request", (request) => {
    if (request.url().endsWith("/api/transcriptions")) sent.push(request.headers()["content-type"]);
  });

  // Cancelling sends nothing.
  await page.getByRole("button", { name: "Speak" }).click();
  await expect(page.getByText("Listening. Press Stop when you are done.")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: "Speak" })).toBeVisible();
  expect(sent).toEqual([]);

  await page.getByRole("button", { name: "Speak" }).click();
  await expect(page.getByText("0:02 of 1:00")).toBeVisible({ timeout: 10_000 });
  await checkPage(page, "listening", [320, 1280]);
  await page.getByRole("button", { name: "Stop and make cards" }).click();

  await expect(page.getByRole("article", { name: "New task 1" })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("Add the influencer review to marketing and follow up next week")).toBeVisible();
  await expect(page.getByLabel("Command")).toHaveValue("");
  expect(sent).toEqual(["audio/wav"]);
  expect(problems).toEqual([]);
});

test("a blocked microphone is explained and typing still works", async ({ page }) => {
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException("no", "NotAllowedError"));
  });
  await signUp(page, unique("blocked"));
  await page.getByRole("button", { name: "Speak" }).click();
  await expect(page.getByRole("alert").getByText(/microphone is blocked/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Speak" })).toBeEnabled();
  await page.getByLabel("Command").fill("Add the influencer review to marketing");
  await page.getByRole("button", { name: "Make cards" }).click();
  await expect(page.getByRole("article", { name: "New task 1" })).toBeVisible();
});
