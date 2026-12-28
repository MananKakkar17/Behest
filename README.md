# Behest

**Your word, put to work.**

Behest is a voice-first operations agent for small businesses: say what you need, approve it, and
it creates tasks, follow-ups and updates, with role-based access.

> **In development.** Typed commands work. Voice and integrations are not built yet.

## Progress

| Phase | What it adds | Status |
|---|---|---|
| 0 | Accounts, workspaces, roles, invitations, audit log, security baseline | Built |
| 1 | Typed command, approval card, task | Built |
| 2 | Tasks, team views | Next |
| 3 | Connections to Notion, Slack and Google Calendar, with each business's own keys | |
| 4 | Voice | |
| 5 | Hardening | |
| 6 | Evaluation, deployment, demo | |

## What works today

- Type a command and get editable approval cards for tasks and follow-ups. Nothing is saved until
  you approve it.
- Create a workspace for a business and sign in.
- Invite people with a one-time link; roles are founder, team lead, team member and finance.
- Each role sees only what it should. Every check happens on the server.
- An activity record that the application cannot edit or delete.

## Stack

FastAPI, LangGraph, Groq, SQLAlchemy, Alembic, PostgreSQL, React, TypeScript, Vite, Tailwind CSS, Playwright.

## Run it on your computer (Windows)

Needs Python 3.14, [uv](https://docs.astral.sh/uv/), Node 22 or newer and PostgreSQL 16 or newer.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev-db.ps1
```

Commands need a free [Groq](https://console.groq.com) key: copy `backend/.env.example` to
`backend/.env` and fill in `GROQ_API_KEY`.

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

- The model only fills in a form. It has no tools, and anything but a task or follow-up is rejected.
- Dates, teams and people are worked out by code. When it is unsure, the card asks you.
- The graph pauses until you decide, and its state is kept in PostgreSQL, so a restart loses nothing.
- Your command and team names go to Groq. Use made-up data.

## Security

- Passwords hashed with Argon2id; sessions in HttpOnly, Secure cookies; only token hashes stored.
- CSRF token and Origin check on every change; strict input shapes; 64 KB request limit.
- Rate limits, a temporary lock after wrong passwords, and Cloudflare Turnstile against bots.
- The application's database role cannot change tables or rewrite the activity record.
- CI runs the tests, Bandit, Semgrep, gitleaks, pip-audit and npm audit, and checks that the
  container does not run as root.

This is a student project. It has had no professional penetration test or compliance review.
