import { expect, test } from "@playwright/test";
import { checkPage, open, PASSWORD, signUp, unique, watch } from "./helpers";

test("change a task by command, ask for the list, and undo", async ({ page }) => {
  const problems: string[] = [];
  watch(page, problems);
  await signUp(page, unique("changes"));
  const command = page.getByLabel("Command");
  const send = () => page.getByRole("button", { name: "Make cards" }).click();

  await command.fill("Add the influencer review to marketing");
  await send();
  const created = page.getByRole("article", { name: "New task 1" });
  await created.getByRole("button", { name: "Approve" }).click();
  await expect(created.getByText("Approved:")).toBeVisible();

  await command.fill("Mark the influencer review done");
  await send();
  const change = page.getByRole("article", { name: "Change 1" });
  await expect(change.getByLabel("Task")).not.toHaveValue("");
  await expect(change.getByLabel("New status")).toHaveValue("done");
  await checkPage(page, "change-card");
  await change.getByRole("button", { name: "Approve" }).click();
  await expect(change.getByText("Change to “Influencer profile review”")).toBeVisible();

  await command.fill("What is on my list?");
  await send();
  await expect(page.getByText("Nothing on the list for that.")).toBeVisible();

  // The Undo button on the change puts the task back on the list.
  await change.getByRole("button", { name: "Undo" }).click();
  await expect(change.getByText("Undone:")).toBeVisible();
  await command.fill("What is on my list?");
  await send();
  const list = page.getByRole("list", { name: "Your list" }).first();
  await expect(list.getByText("Influencer profile review")).toBeVisible();
  await checkPage(page, "my-list");

  // And "undo" as a command takes the task itself back, after approval.
  await command.fill("Undo that");
  await send();
  const undo = page.getByRole("article", { name: "Undo 1" });
  await expect(undo.getByText("the new task “Influencer profile review”")).toBeVisible();
  await undo.getByRole("button", { name: "Approve" }).click();
  await expect(created.getByText("Undone:")).toBeVisible();
  await expect(page.getByText("No tasks yet.")).toBeVisible();
  await checkPage(page, "undone");
  expect(problems).toEqual([]);
});

test("the founder gives a member a new password by link", async ({ browser }) => {
  const problems: string[] = [];
  const founder = await open(browser, problems);
  await signUp(founder, unique("resetter"));
  await founder.getByRole("link", { name: "Team", exact: true }).click();
  const email = unique("forgetful");
  await founder.getByLabel("Email").fill(email);
  await founder.getByRole("button", { name: "Create invitation link" }).click();
  const member = await open(browser, problems);
  await member.goto((await founder.getByTestId("invite-link").textContent())!);
  await member.getByLabel("Your name").fill("Ravi");
  await member.getByLabel("Choose a password").fill(PASSWORD);
  await member.getByRole("button", { name: "Join workspace" }).click();
  await expect(member.getByRole("heading", { name: "Hello, Ravi" })).toBeVisible();

  await founder.reload();
  await founder.getByRole("button", { name: "Reset password" }).click();
  const link = (await founder.getByTestId("reset-link").textContent())!;
  await checkPage(founder, "team-reset-link");

  const later = await open(browser, problems);
  await later.goto(link);
  await expect(later.getByText(email)).toBeVisible();
  await checkPage(later, "reset");
  const password = `${PASSWORD}-new`;
  await later.getByLabel("New password").fill(password);
  await later.getByRole("button", { name: "Save password" }).click();
  await expect(later.getByRole("heading", { name: "Password changed" })).toBeVisible();

  await member.reload();
  await expect(member.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await later.getByRole("link", { name: "Go to sign in" }).click();
  await later.getByLabel("Email").fill(email);
  await later.getByLabel("Password").fill(password);
  await expect(later.locator('input[name="cf-turnstile-response"]')).toHaveValue(/.+/, { timeout: 30_000 });
  await later.getByRole("button", { name: "Sign in" }).click();
  await expect(later.getByRole("heading", { name: "Hello, Ravi" })).toBeVisible();
  expect(problems).toEqual([]);
});
