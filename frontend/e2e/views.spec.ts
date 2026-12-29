import { expect, test } from "@playwright/test";
import { checkPage, open, PASSWORD, signUp, unique } from "./helpers";

test("tasks are edited and moved, and finance sees only the payment", async ({ browser }) => {
  const problems: string[] = [];
  const founder = await open(browser, problems);
  await signUp(founder, unique("views"));
  await founder.getByLabel("Command").fill("Add the influencer review to marketing");
  await founder.getByRole("button", { name: "Make cards" }).click();
  await founder.getByRole("article", { name: "New task 1" }).getByRole("button", { name: "Approve" }).click();

  const row = founder.getByRole("listitem", { name: "Influencer profile review" });
  await row.getByLabel("Status of Influencer profile review").selectOption("in_progress");
  await expect(row.getByLabel("Status of Influencer profile review")).toHaveValue("in_progress");
  await row.getByRole("button", { name: "Edit Influencer profile review" }).click();
  await row.getByLabel("Amount", { exact: true }).fill("1500.5");
  await row.getByLabel("Vendor").fill("PrintCo");
  await row.getByLabel("Private notes").fill("margin is thin");
  await checkPage(founder, "editing");
  await row.getByRole("button", { name: "Save" }).click();
  await expect(row.getByText(/Amount 1,500\.50 · PrintCo/)).toBeVisible();

  await founder.getByRole("link", { name: "Team", exact: true }).click();
  await founder.getByLabel("Email").fill(unique("money"));
  await founder.getByLabel("Role", { exact: true }).selectOption("finance");
  await founder.getByRole("button", { name: "Create invitation link" }).click();
  const link = await founder.getByTestId("invite-link").innerText();

  const finance = await open(browser, problems);
  await finance.goto(link);
  await finance.getByLabel("Your name").fill("Ravi");
  await finance.getByLabel("Password").fill(PASSWORD);
  await finance.getByRole("button", { name: "Join workspace" }).click();
  await expect(finance.getByRole("heading", { name: "Payments" })).toBeVisible();
  await expect(finance.getByText(/Amount 1,500\.50 · PrintCo · .*Not paid/)).toBeVisible();
  await expect(finance.getByText("margin is thin")).toHaveCount(0);
  await expect(finance.getByText("Marketing")).toHaveCount(0);
  await finance.getByRole("button", { name: "Mark as paid" }).click();
  await expect(finance.getByRole("button", { name: "Mark as not paid" })).toBeVisible();
  await checkPage(finance, "payments");
  expect(problems).toEqual([]);
});

test("a business adds its own key, and its assistant proposes a task", async ({ page, playwright }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  await signUp(page, unique("connect"));
  await page.getByRole("link", { name: "Connections" }).click();
  await expect(page.getByText("You are using the built-in key.")).toBeVisible();

  const key = page.getByLabel("Your Groq key");
  await key.fill(`gsk_refused${"0".repeat(24)}`);
  await page.getByRole("button", { name: "Check and save" }).click();
  await expect(page.getByText("Groq refused this key")).toBeVisible();
  await key.fill(`gsk_browsertest${"0".repeat(16)}WXYZ`);
  await page.getByRole("button", { name: "Check and save" }).click();
  await expect(page.getByText("Your key ending WXYZ is in use.")).toBeVisible();
  await expect(key).toHaveValue("");

  await page.getByLabel("Name for this assistant").fill("Test assistant");
  await page.getByRole("button", { name: "Create token" }).click();
  const token = await page.getByTestId("agent-token").innerText();
  await checkPage(page, "connections");

  // The assistant: no cookies, no Origin, only its token.
  const assistant = await playwright.request.newContext({
    extraHTTPHeaders: { Authorization: `Bearer ${token}`, Accept: "application/json, text/event-stream" },
  });
  const reply = await assistant.post("http://localhost:4173/api/mcp", {
    data: {
      jsonrpc: "2.0",
      id: 1,
      method: "tools/call",
      params: {
        name: "propose_tasks",
        arguments: { tasks: [{ title: "Reply to the distributor", team: "Sales", due: "tomorrow" }] },
      },
    },
  });
  expect(reply.status()).toBe(200);
  expect((await reply.json()).result.isError).toBeFalsy();

  await page.getByRole("link", { name: "Home" }).click();
  await expect(page.getByText("Proposed by Test assistant")).toBeVisible();
  await expect(page.getByText("No tasks yet.")).toBeVisible();
  await page.getByRole("article", { name: "New task 1" }).getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("listitem", { name: "Reply to the distributor" })).toBeVisible();

  await page.getByRole("link", { name: "Connections" }).click();
  await page.getByRole("button", { name: "Remove Test assistant" }).click();
  await expect(page.getByRole("button", { name: "Remove Test assistant" })).toHaveCount(0);
  const after = await assistant.post("http://localhost:4173/api/mcp", {
    data: { jsonrpc: "2.0", id: 2, method: "tools/list" },
  });
  expect(after.status()).toBe(401);
  await page.getByRole("button", { name: "Remove key" }).click();
  await expect(page.getByText("You are using the built-in key.")).toBeVisible();
  await assistant.dispose();
  expect(problems).toEqual([]);
});
