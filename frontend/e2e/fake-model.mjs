// Stands in for Groq, Notion, Slack and Google during browser tests: same shapes, fixed answers.
import { createServer } from "node:http";

const action = (values) => ({
  title: null, team: null, assignee: null, priority: null, task: null, status: null,
  due_phrase: null, refers_to: null, when_phrase: null, ...values,
});

const columns = { Name: { type: "title" } };
let posts = 0;

function services(request, response, body) {
  const url = new URL(request.url, "http://127.0.0.1:4199");
  const path = url.pathname;
  const json = (data) => {
    response.setHeader("Content-Type", "application/json");
    response.end(JSON.stringify(data));
  };
  if (path === "/google/auth") {
    // What Google's consent screen does after "Allow": send the browser back with a code.
    const back = `${url.searchParams.get("redirect_uri")}?code=fake-code&state=${url.searchParams.get("state")}`;
    response.writeHead(302, { Location: back });
    return response.end();
  }
  if (path === "/google/token") {
    const scope = "https://www.googleapis.com/auth/calendar.events";
    return json({ access_token: "a", refresh_token: "r", scope });
  }
  if (path === "/google/revoke") return json({});
  if (path.startsWith("/google/calendar/")) return json({ htmlLink: "https://calendar.google.com/event" });
  if (path === "/notion/v1/users/me") return json({ name: "Test workspace" });
  if (path === "/notion/v1/search") return json({ results: [{ id: "db-1", title: [{ plain_text: "Tasks" }] }] });
  if (path === "/notion/v1/data_sources/db-1/query") return json({ results: [] });
  if (path === "/notion/v1/data_sources/db-1") {
    for (const [name, config] of Object.entries(request.method === "PATCH" ? JSON.parse(body).properties : {})) {
      columns[name] = { type: Object.keys(config)[0] };
    }
    return json({ properties: columns });
  }
  if (path.startsWith("/notion/v1/pages")) return json({ id: "page-1", url: "https://www.notion.so/page-1" });
  if (path === "/slack/auth.test") return json({ ok: true, team: "Lotus" });
  if (path === "/slack/conversations.list") return json({ ok: true, channels: [{ id: "C0MARKET", name: "marketing" }] });
  if (path === "/slack/auth.revoke") return json({ ok: true });
  if (path === "/slack/chat.postMessage") {
    posts += 1;
    // The first message fails, so the test can see the failure and send it again.
    return json(posts === 1 ? { ok: false, error: "not_in_channel" } : { ok: true, ts: "1.1" });
  }
  response.statusCode = 404;
  return json({});
}

createServer((request, response) => {
  let body = "";
  request.on("data", (chunk) => (body += chunk));
  request.on("end", () => {
    if (/^\/(notion|slack|google)\//.test(request.url)) return services(request, response, body);
    if (request.url.endsWith("/audio/transcriptions")) {
      response.setHeader("Content-Type", "application/json");
      const spoken = "Add the influencer review to marketing and follow up next week";
      return response.end(JSON.stringify({ text: spoken }));
    }
    if (request.method !== "POST") {
      // Listing models is how a business's key is checked.
      response.statusCode = request.headers.authorization?.includes("refused") ? 401 : 200;
      return response.end("ready");
    }
    const command = JSON.parse(body).messages.at(-1).content;
    let extraction = {
      actions: [
        action({
          type: "create_task",
          title: command.includes("<") ? command : "Influencer profile review",
          team: "Marketing", priority: "high", due_phrase: "tomorrow",
        }),
        action({ type: "create_followup", refers_to: 0, when_phrase: "next week" }),
      ],
      unclear: [],
    };
    // The three commands that work on tasks that already exist.
    if (command.startsWith("Mark ")) {
      extraction = { actions: [action({ type: "update_task", task: "influencer review", status: "done" })], unclear: [] };
    }
    if (command.startsWith("What is on my list")) extraction = { actions: [action({ type: "show_list" })], unclear: [] };
    if (command.startsWith("Undo")) extraction = { actions: [action({ type: "undo" })], unclear: [] };
    response.setHeader("Content-Type", "application/json");
    response.end(JSON.stringify({ choices: [{ message: { content: JSON.stringify(extraction) } }], usage: { total_tokens: 1 } }));
  });
}).listen(4199, "127.0.0.1");
