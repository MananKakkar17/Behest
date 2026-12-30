import { type FormEvent, useState } from "react";
import { DeleteData } from "../components/DeleteData";
import { TwoStep } from "../components/TwoStep";
import { Button, Card, Field, Notice, PageTitle } from "../components/ui";
import { api, ApiError, type Me, setCsrfToken } from "../lib/api";

export function Account({ me }: { me: Me }) {
  const [error, setError] = useState<ApiError>();
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    setBusy(true);
    setError(undefined);
    setDone(false);
    try {
      const updated = await api<Me>("/auth/password", "POST", Object.fromEntries(new FormData(form)));
      setCsrfToken(updated.csrf_token);
      form.reset();
      setDone(true);
    } catch (cause) {
      setError(cause as ApiError);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageTitle title="Account">
        <span className="wrap-anywhere">{me.email}</span>
      </PageTitle>
      <div className="grid grid-cols-1 gap-4">
      <TwoStep me={me} />
      <Card title="Change password">
        <form onSubmit={submit} className="grid max-w-sm grid-cols-1 gap-3">
          <Notice>{error && !Object.keys(error.fields).length && error.message}</Notice>
          <Field label="Current password" name="current_password" type="password" autoComplete="current-password" required error={error?.fields.current_password} />
          <Field label="New password" name="new_password" type="password" autoComplete="new-password" required hint="At least 12 characters. Other devices and assistants are disconnected." error={error?.fields.new_password} />
          <Button type="submit" busy={busy} className="justify-self-start">
            Change password
          </Button>
          <p role="status" className="font-medium">
            {done && "Password changed."}
          </p>
        </form>
      </Card>
      <DeleteData me={me} />
      </div>
    </>
  );
}
