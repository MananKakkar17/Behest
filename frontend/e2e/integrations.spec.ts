import { expect, test } from "@playwright/test";
import { checkPage, signUp, unique, watch } from "./helpers";

test("a business connects its tools and an approved task reaches them", async ({ page }) => {
  const problems: string[] = [];
  watch(page, problems);
  await signUp(page, unique("tools"));
  await page.getByRole("link", { name: "Connections" }).click();

  await page.getByLabel("Notion token").fill(`ntn_${"b".repeat(30)}`);
  await page.getByRole("button", { name: "Connect Notion" }).click();
  await page.getByLabel("Marketing database").selectOption({ label: "Tasks" });
  await expect(page.getByLabel("Marketing database")).toHaveValue("db-1");

  await page.getByLabel("Slack token").fill(`xoxb-test-${"b".repeat(30)}`);
  await page.getByRole("button", { name: "Connect Slack" }).click();
  await page.getByLabel("Marketing channel").selectOption({ label: "#marketing" });
  await expect(page.getByLabel("Marketing channel")).toHaveValue("C0MARKET");
  await page.getByRole("button", { name: "Test Slack" }).click();
  await expect(page.getByText("Slack is working.")).toBeVisible();

  await page.getByLabel("Client ID").fill("123456-behest.apps.googleusercontent.com");
  await page.getByLabel("Client secret").fill("browser-test-client-secret");
  await page.getByRole("button", { name: "Save client" }).click();
  await page.getByRole("button", { name: "Sign in with Google" }).click();
  await expect(page.getByText("Connected. Follow-ups go to your primary calendar.")).toBeVisible();
  await checkPage(page, "integrations");

  await page.getByRole("link", { name: "Home" }).click();
  await page.getByLabel("Command").fill("Add the influencer review to marketing and follow up next week");
  await page.getByRole("button", { name: "Make cards" }).click();
  const card = page.getByRole("article", { name: "New task 1" });
  await expect(card.getByText("Approving also sends this to Notion (Tasks) and Slack #marketing.")).toBeVisible();
  const followUp = page.getByRole("article", { name: "Follow-up 2" });
  await expect(followUp.getByText(/Google Calendar/)).toBeVisible();
  await checkPage(page, "destinations", [360, 1280]);
  await card.getByRole("button", { name: "Approve" }).click();
  await followUp.getByRole("button", { name: "Approve" }).click();

  const task = page.getByRole("listitem", { name: "Influencer profile review" });
  await expect(task.getByText("Notion: sent.")).toBeVisible({ timeout: 15_000 });
  await expect(task.getByText("Calendar: sent.")).toBeVisible({ timeout: 15_000 });
  await expect(task.getByText(/Slack: not sent\. Invite the app/)).toBeVisible({ timeout: 15_000 });
  await checkPage(page, "deliveries");
  await task.getByRole("button", { name: "Send again to Slack" }).click();
  await expect(task.getByText("Slack: sent.")).toBeVisible({ timeout: 15_000 });

  await page.getByRole("link", { name: "Connections" }).click();
  await page.getByRole("button", { name: "Disconnect Slack" }).click();
  await expect(page.getByRole("button", { name: "Connect Slack" })).toBeVisible();
  expect(problems).toEqual([]);
});
