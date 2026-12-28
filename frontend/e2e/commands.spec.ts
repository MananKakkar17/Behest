import { expect, test } from "@playwright/test";
import { checkPage, signUp, unique, watch } from "./helpers";

test("a command becomes cards, and only approval creates the task", async ({ page }) => {
  const problems: string[] = [];
  watch(page, problems);
  await signUp(page, unique("commands"));
  await expect(page.getByText("No tasks yet.")).toBeVisible();

  await page.getByLabel("Command").fill("Add the influencer review to marketing and follow up next week");
  await page.getByRole("button", { name: "Make cards" }).click();
  const task = page.getByRole("article", { name: "New task 1" });
  const followUp = page.getByRole("article", { name: "Follow-up 2" });
  await expect(task.getByLabel("Title")).toHaveValue("Influencer profile review");
  await expect(task.getByLabel("Due date")).not.toHaveValue("");
  await expect(followUp.getByRole("button", { name: "Approve" })).toBeDisabled();
  await expect(page.getByText("No tasks yet.")).toBeVisible();
  await checkPage(page, "cards");

  // A reload must not lose what is waiting.
  await page.reload();
  await task.getByLabel("Title").fill("");
  await task.getByRole("button", { name: "Approve" }).click();
  await expect(task.getByText("Enter a title")).toBeVisible();
  await task.getByLabel("Title").fill("Review the influencer shortlist");
  await task.getByRole("button", { name: "Approve" }).click();
  await expect(task.getByText("Approved:")).toBeVisible();
  await followUp.getByRole("button", { name: "Approve" }).click();
  await expect(followUp.getByText("Approved:")).toBeVisible();
  await expect(page.getByText(/Marketing · High priority · Due /)).toBeVisible();
  await checkPage(page, "tasks");

  await page.getByRole("link", { name: "Activity" }).click();
  await expect(page.getByText("Created the task")).toBeVisible();
  expect(problems).toEqual([]);
});

test("rejecting leaves nothing behind, and markup in a title stays text", async ({ page }) => {
  await signUp(page, unique("reject"));
  await page.getByLabel("Command").fill('<img src=x onerror="window.pwned=1">');
  await page.getByRole("button", { name: "Make cards" }).click();
  const task = page.getByRole("article", { name: "New task 1" });
  await task.getByRole("button", { name: "Reject" }).click();
  await expect(task.getByText("Rejected:")).toBeVisible();
  await expect(page.getByRole("article", { name: "Follow-up 2" }).getByText("Rejected:")).toBeVisible();
  await expect(page.getByText("No tasks yet.")).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { pwned?: number }).pwned)).toBeUndefined();
});
