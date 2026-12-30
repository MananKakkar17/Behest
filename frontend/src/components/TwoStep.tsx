import { type FormEvent, useState } from "react";
import { encode } from "uqr";
import { api, ApiError, type Me } from "../lib/api";
import { useSetMe } from "../lib/session";
import { Button, Card, Field, Notice } from "./ui";

/** Drawn as one SVG path, so nothing is injected as HTML. */
function QrCode({ text }: { text: string }) {
  const { data, size } = encode(text, { border: 2 });
  const path = data.flatMap((row, y) => row.map((dark, x) => (dark ? `M${x} ${y}h1v1h-1z` : ""))).join("");
  return (
    <svg
      viewBox={`0 0 ${size} ${size}`}
      className="size-48 rounded-lg border border-line bg-surface"
      role="img"
      aria-label="QR code for your authenticator app"
      shapeRendering="crispEdges"
    >
      <path d={path} className="fill-ink" />
    </svg>
  );
}

export function TwoStep({ me }: { me: Me }) {
  const setMe = useSetMe();
  const [setup, setSetup] = useState<{ secret: string; uri: string }>();
  const [codes, setCodes] = useState<string[]>();
  const [error, setError] = useState<ApiError>();
  const [busy, setBusy] = useState(false);

  async function send(event: FormEvent<HTMLFormElement>, step: "setup" | "enable" | "disable") {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    setBusy(true);
    setError(undefined);
    try {
      if (step === "setup") {
        setSetup(await api<{ secret: string; uri: string }>("/account/two-step/setup", "POST", values));
      } else if (step === "enable") {
        const result = await api<{ me: Me; backup_codes: string[] }>("/account/two-step/enable", "POST", values);
        setCodes(result.backup_codes);
        setSetup(undefined);
        setMe(result.me);
      } else {
        setMe(await api<Me>("/account/two-step/disable", "POST", values));
        setCodes(undefined);
      }
      form.reset();
    } catch (cause) {
      setError(cause as ApiError);
    } finally {
      setBusy(false);
    }
  }

  const notice = <Notice>{error && !Object.keys(error.fields).length && error.message}</Notice>;
  const password = (
    <Field label="Your password" name="password" type="password" autoComplete="current-password" required error={error?.fields.password} />
  );
  const code = (hint: string) => (
    <Field label="Two-step code" name="code" autoComplete="one-time-code" maxLength={20} required hint={hint} error={error?.fields.code} />
  );

  return (
    <Card title="Two-step login">
      <p role="status" className="mb-3 font-medium">
        {me.two_step
          ? `On. Signing in needs your password and a code. Backup codes left: ${me.backup_codes_left}.`
          : me.role === "founder"
            ? "Off. Turn it on: your account controls the whole business."
            : "Off."}
      </p>

      {codes && (
        <div className="mb-4 rounded-lg border border-accent p-3">
          <p className="font-semibold">Save these backup codes now. They are not shown again.</p>
          <p className="mb-2 max-w-prose text-quiet">Each one signs you in once if you lose your phone.</p>
          <ul aria-label="Backup codes" className="grid max-w-sm grid-cols-1 gap-x-4 font-mono text-lg whitespace-nowrap sm:grid-cols-2">
            {codes.map((backup) => (
              <li key={backup}>{backup}</li>
            ))}
          </ul>
          <Button tone="secondary" className="mt-3" onClick={() => setCodes(undefined)}>
            I saved them
          </Button>
        </div>
      )}

      {me.two_step ? (
        <form onSubmit={(e) => send(e, "disable")} className="grid max-w-sm grid-cols-1 gap-3">
          {notice}
          {password}
          {code("From your app, or a backup code.")}
          <Button type="submit" tone="secondary" busy={busy} className="justify-self-start">
            Turn off
          </Button>
        </form>
      ) : setup ? (
        <form onSubmit={(e) => send(e, "enable")} className="grid max-w-sm grid-cols-1 gap-3">
          <p>Scan this with an authenticator app, such as Google Authenticator or Microsoft Authenticator.</p>
          <QrCode text={setup.uri} />
          <p>
            Cannot scan? Enter this key in the app:
            <code data-testid="setup-key" className="block font-mono text-lg break-all">
              {setup.secret}
            </code>
          </p>
          <a href={setup.uri} className="justify-self-start text-accent-text underline underline-offset-4">
            Open in an app on this device
          </a>
          {notice}
          {code("The six digits your app shows now.")}
          <Button type="submit" busy={busy} className="justify-self-start">
            Turn on
          </Button>
        </form>
      ) : (
        <form onSubmit={(e) => send(e, "setup")} className="grid max-w-sm grid-cols-1 gap-3">
          <p>A second code from your phone, so a stolen password is not enough.</p>
          {notice}
          {password}
          <Button type="submit" busy={busy} className="justify-self-start">
            Set up
          </Button>
        </form>
      )}
    </Card>
  );
}
