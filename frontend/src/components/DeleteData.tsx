import { type FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError, type Me } from "../lib/api";
import { useSetMe } from "../lib/session";
import { Button, Card, Field, Notice } from "./ui";

export function DeleteData({ me }: { me: Me }) {
  const setMe = useSetMe();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<ApiError>();
  const [busy, setBusy] = useState(false);
  const founder = me.role === "founder";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(event.currentTarget));
    setBusy(true);
    setError(undefined);
    try {
      await api("/account/delete", "POST", values);
      navigate("/login");
      setMe(null);
    } catch (cause) {
      setError(cause as ApiError);
      setBusy(false);
    }
  }

  return (
    <Card title="Your data">
      <p className="max-w-prose">
        {founder
          ? "Deleting removes the whole business: every person, task, connection and record. It cannot be undone."
          : "Deleting removes your name, email, password and the commands you gave. Tasks stay with the business. It cannot be undone."}
      </p>
      <p className="mt-1 max-w-prose text-quiet">
        Copies already in Notion, Slack or Google Calendar stay there.{" "}
        <Link to="/privacy" className="text-accent-text underline underline-offset-4">
          What Behest keeps
        </Link>
      </p>
      {open ? (
        <form onSubmit={submit} className="mt-4 grid max-w-sm grid-cols-1 gap-3">
          <Notice>{error && !Object.keys(error.fields).length && error.message}</Notice>
          <Field label="Your password" name="password" type="password" autoComplete="current-password" required error={error?.fields.password} />
          {me.two_step && (
            <Field label="Two-step code" name="code" autoComplete="one-time-code" maxLength={20} required error={error?.fields.code} />
          )}
          {founder && (
            <Field label="Type the business name" name="confirm" autoComplete="off" maxLength={80} required hint={me.workspace_name} error={error?.fields.confirm} />
          )}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" busy={busy}>
              Delete for good
            </Button>
            <Button type="button" tone="secondary" onClick={() => setOpen(false)}>
              Keep it
            </Button>
          </div>
        </form>
      ) : (
        <Button tone="secondary" className="mt-4" onClick={() => setOpen(true)}>
          {founder ? "Delete the business" : "Delete my account"}
        </Button>
      )}
    </Card>
  );
}
