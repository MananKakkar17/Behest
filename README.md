# Behest

**Your word, put to work.**

Behest is a voice-first operations agent for small businesses: say what you need, approve it, and
it creates tasks, follow-ups and updates, with role-based access.

> **In development.** Typed and spoken commands, tasks and connections work. It is not deployed yet.
> The Notion, Slack and Google Calendar connections are tested against stand-ins, not yet live accounts.

## Progress

| Phase | What it adds | Status |
|---|---|---|
| 0 | Accounts, workspaces, roles, invitations, audit log, security baseline | Built |
| 1 | Typed command, approval card, task | Built |
| 2 | Tasks, team views, own key, own assistant (MCP) | Built |
| 3 | Connections to Notion, Slack and Google Calendar, with each business's own keys | Built |
| 4 | Voice | Built |
| 5 | Hardening: two-step login, delete your data, privacy page | Built |
| 6 | Commands that change, list and undo; password reset links; evaluation, demo video | Built; demo video to come |
| 7–11 | Daily helpers with phone alerts and repeating tasks, marketing and sales, commerce and finance, insight, look, landing page and final README | |
| 12 | Deployment and public demo | |

## What works today

- Say "mark the influencer review done" or "move the demo deck to Friday". The card names the task,
  and if more than one fits, you choose.
- Ask "what is on my list?" or "what is overdue in sales?". The answer is worked out by code from the
  tasks you are allowed to see.
- Undo something you approved, for 24 hours, by button or by saying "undo that". Nothing is deleted,
  and copies sent to Notion, Slack and Calendar are removed.
- A founder can give a team member a one-time link to choose a new password.
- Measured on 30 typed commands that nothing was tuned on: 27 of 30 cards fully right
  ([report](backend/evals/heldout.md)).
- Two-step login with any authenticator app, with one-time backup codes.
- Delete your data: a founder removes the whole business, anyone else removes themselves. A privacy
  page says what is kept and where it goes.
- Speak a command instead of typing it. The words become the same cards, which you approve. The
  recording goes to Groq and is not kept.
- Approved tasks can be copied to the team's Notion database and Slack channel, and follow-ups to
  Google Calendar. Each send shows as sent, waiting or not sent, with a way to send again.
- Tasks with status, priority, dates, assignee and amount. Each role sees only its own slice, and
  finance is sent only the payment fields.
- A business can add its own Groq key (encrypted, never shown again).
- A person can connect their own assistant over [MCP](https://modelcontextprotocol.io). It can read
  their tasks and propose new ones. It cannot approve, change or delete anything.
- Type a command and get editable approval cards for tasks and follow-ups. Nothing is saved until
  you approve it.
- Create a workspace for a business and sign in.
- Invite people with a one-time link; roles are founder, team lead, team member and finance.
- Each role sees only what it should. Every check happens on the server.
- An activity record that the application cannot edit. Entries go only when their data is deleted.

## Stack

FastAPI, LangGraph, Groq, SQLAlchemy, Alembic, PostgreSQL, React, TypeScript, Vite, Tailwind CSS, Playwright.

## Run it on your computer (Windows)

Needs Python 3.14, [uv](https://docs.astral.sh/uv/), Node 22 or newer and PostgreSQL 16 or newer.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev-db.ps1
```

Commands need a free [Groq](https://console.groq.com) key: copy `backend/.env.example` to
`backend/.env` and fill in `GROQ_API_KEY`. To let businesses add their own keys, fill in
`SECRETS_KEY` too (the example file shows how to make one).

API (keep this terminal open):

```powershell
cd backend; uv run python -m app.serve --reload
```

Web app (in a second terminal), then open http://localhost:5173:

```powershell
cd frontend; npm install; npm run dev
```

## Tests

```powershell
cd backend; uv run pytest
```

```powershell
cd frontend; npx playwright test
```

Start the database first. The browser tests use ports 8000 and 4173, so stop the API before them.

## How a command is handled

A LangGraph graph: `extract -> resolve -> wait for approval -> execute`.

- The model only fills in a form. It has no tools, and anything it names outside a short list (create,
  change, follow up, list, undo) is rejected. It is never sent your task titles.
- Dates, teams and people are worked out by code. When it is unsure, the card asks you.
- The graph pauses until you decide, and its state is kept in PostgreSQL, so a restart loses nothing.
- Your command and team names go to Groq. Use made-up data.

## How voice works

The browser records, converts to 16 kHz mono WAV and uploads it. The server checks type, length and
silence, applies daily limits, and asks Whisper on Groq for the words. Those go through the ordinary
command path, so voice cannot do anything typing cannot.

## How work reaches other tools

The task and the instruction to send it are saved in one database transaction. A background worker
delivers it and retries. Notion is searched before creating, and Calendar events have fixed IDs, so
retries make no duplicates. A Slack message that may have arrived is never repeated without asking.

## Security

- Passwords hashed with Argon2id; sessions in HttpOnly, Secure cookies; only token hashes stored.
- CSRF token and Origin check on every change; strict input shapes; 64 KB request limit.
- Each business's tokens are encrypted, visible only as their last four characters, and founder-only.
  Google sign-in uses a single-use state and PKCE.
- Rate limits, a temporary lock after wrong passwords, and Cloudflare Turnstile against bots.
- Password reset links are made by the founder, work once, last an hour and leave two-step login on.
- Optional two-step login (RFC 6238). The secret is encrypted, each code works once, and wrong codes
  count towards the lock.
- The application's database role cannot change tables or rewrite the activity record. The one
  exception is a database function that removes entries only after their data has been deleted.
- CI runs the tests, Bandit, Semgrep, gitleaks, pip-audit and npm audit, and checks that the
  container does not run as root.

This is a student project. It has had no professional penetration test or compliance review.
