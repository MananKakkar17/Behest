// Stands in for Groq during browser tests: same request and reply shape, fixed answers.
import { createServer } from "node:http";

const action = (values) => ({
  title: null, team: null, assignee: null, priority: null,
  due_phrase: null, refers_to: null, when_phrase: null, ...values,
});

createServer((request, response) => {
  let body = "";
  request.on("data", (chunk) => (body += chunk));
  request.on("end", () => {
    if (request.method !== "POST") {
      // Listing models is how a business's key is checked.
      response.statusCode = request.headers.authorization?.includes("refused") ? 401 : 200;
      return response.end("ready");
    }
    const command = JSON.parse(body).messages.at(-1).content;
    const extraction = {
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
    response.setHeader("Content-Type", "application/json");
    response.end(JSON.stringify({ choices: [{ message: { content: JSON.stringify(extraction) } }], usage: { total_tokens: 1 } }));
  });
}).listen(4199, "127.0.0.1");
