import { defineConfig, devices } from "@playwright/test";

const OWNER = process.env.E2E_OWNER_URL ?? "postgresql+psycopg://postgres@127.0.0.1:54329/behest_e2e";
const APP = process.env.E2E_APP_URL ?? "postgresql+psycopg://behest_app:behest_dev@127.0.0.1:54329/behest_e2e";

export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  timeout: 60_000,
  reporter: "list",
  use: {
    baseURL: "http://localhost:4173",
    trace: "retain-on-failure",
    // Use the Edge that ships with Windows; CI installs Chromium.
    ...(process.env.CI ? {} : { channel: "msedge" }),
  },
  projects: [{ name: "desktop", use: { ...devices["Desktop Chrome"], ...(process.env.CI ? {} : { channel: "msedge" }) } }],
  webServer: [
    { command: "node e2e/fake-model.mjs", url: "http://127.0.0.1:4199", reuseExistingServer: false },
    {
      command: "uv run alembic upgrade head && uv run python -m app.serve",
      cwd: "../backend",
      url: "http://127.0.0.1:8000/api/health",
      reuseExistingServer: false,
      env: {
        ENV: "test",
        DATABASE_URL: APP,
        MIGRATION_DATABASE_URL: OWNER,
        APP_ORIGIN: "http://localhost:4173",
        COOKIE_SECURE: "true",
        TRUSTED_PROXY_HOPS: "1",
        // Stand-ins for Notion, Slack and Google, served by the same small fake server.
        NOTION_BASE_URL: "http://127.0.0.1:4199/notion",
        SLACK_BASE_URL: "http://127.0.0.1:4199/slack",
        GOOGLE_AUTH_URL: "http://127.0.0.1:4199/google/auth",
        GOOGLE_TOKEN_URL: "http://127.0.0.1:4199/google/token",
        GOOGLE_REVOKE_URL: "http://127.0.0.1:4199/google/revoke",
        GOOGLE_API_URL: "http://127.0.0.1:4199/google/calendar",
        GROQ_BASE_URL: "http://127.0.0.1:4199/openai/v1",
        GROQ_API_KEY: "browser-test-key",
        SECRETS_KEY: Buffer.from("browser-test-key-browser-test-12").toString("base64url") + "=",
        // Cloudflare's published test keys: the real widget, which always passes.
        TURNSTILE_SITE_KEY: "1x00000000000000000000AA",
        TURNSTILE_SECRET_KEY: "1x0000000000000000000000000000000AA",
      },
    },
    { command: "npm run build && npm run preview", url: "http://localhost:4173", reuseExistingServer: false },
  ],
});
