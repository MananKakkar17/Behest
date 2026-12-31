import { useMutation, useQuery } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useCallback, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { Turnstile } from "../components/Turnstile";
import { Button, Field, Loading, Notice } from "../components/ui";
import { api, ApiError, type Me, ROLE_NAMES, type Role } from "../lib/api";
import { useSetMe } from "../lib/session";

function AuthLayout({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="grid min-h-svh grid-cols-1 lg:grid-cols-2">
      <aside className="flex flex-col justify-between gap-6 bg-ink px-6 py-8 text-paper lg:p-12">
        <p className="text-xl font-semibold">Behest</p>
        <div>
          <p className="text-3xl font-semibold text-balance lg:text-5xl">Your word, put to work.</p>
          <p className="mt-4 max-w-md text-quiet-on-ink">
            Say what you need. Approve it. Your team gets it.
          </p>
        </div>
        <p className="hidden text-quiet-on-ink lg:block">A portfolio project, in development.</p>
      </aside>
      <main className="grid grid-cols-1 place-items-center px-6 py-10">
        <div className="w-full max-w-sm min-w-0">
          <h1 className="mb-6 text-2xl font-semibold">{title}</h1>
          {children}
          {/* After the form, so the keyboard reaches the form first. */}
          <p className="mt-3">
            <Link to="/privacy" className="text-accent-text underline underline-offset-4">
              Privacy
            </Link>
          </p>
        </div>
      </main>
    </div>
  );
}

/** Shared submit handling: busy state, field errors, and a fresh human check after a failure. */
function useAuthForm(path: string) {
  const setMe = useSetMe();
  const [error, setError] = useState<ApiError>();
  const [busy, setBusy] = useState(false);
  const [captcha, setCaptcha] = useState<string>();
  const [attempt, setAttempt] = useState(0);
  const [sent, setSent] = useState<string[]>([]);
  const onToken = useCallback((token: string | undefined) => setCaptcha(token), []);

  async function submit(event: FormEvent<HTMLFormElement>, extra: Record<string, unknown> = {}) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    data.delete("cf-turnstile-response"); // the widget adds its own field; the token is sent separately
    const values = Object.fromEntries(data);
    setSent(Object.keys(values));
    setBusy(true);
    setError(undefined);
    try {
      setMe(await api<Me>(path, "POST", { ...values, ...extra }));
    } catch (cause) {
      setError(cause as ApiError);
      setCaptcha(undefined);
      setAttempt((n) => n + 1);
    } finally {
      setBusy(false);
    }
  }
  const check = <Turnstile key={attempt} onToken={onToken} />;
  // A problem that belongs to no visible field must still be shown.
  const shownOnField = error && Object.keys(error.fields).some((field) => sent.includes(field));
  const notice = shownOnField ? undefined : error?.message;
  return { submit, error, notice, busy, captcha, check };
}

const Trap = () => (
  <div className="trap" aria-hidden="true">
    <input name="website" tabIndex={-1} autoComplete="off" />
  </div>
);

export function Login() {
  const form = useAuthForm("/auth/login");
  // The server asks for a code only after the password was right. Once asked, keep the box.
  const [asked, setAsked] = useState(false);
  const codeProblem = form.error?.fields.code;
  if (codeProblem && !asked) setAsked(true);
  return (
    <AuthLayout title="Sign in">
      <form className="grid grid-cols-1 gap-3" onSubmit={(e) => form.submit(e, { captcha_token: form.captcha })}>
        <Notice>{codeProblem ? undefined : form.notice}</Notice>
        <Field label="Email" name="email" type="email" autoComplete="username" required />
        <Field label="Password" name="password" type="password" autoComplete="current-password" required />
        {asked && (
          <Field label="Two-step code" name="code" autoComplete="one-time-code" maxLength={20} required autoFocus hint="From your authenticator app, or a backup code." error={codeProblem} />
        )}
        <Trap />
        {form.check}
        <Button type="submit" busy={form.busy}>
          Sign in
        </Button>
      </form>
      <p className="mt-3 text-quiet">Forgot your password? Ask your founder for a reset link.</p>
      <p className="mt-6">
        New here?{" "}
        <Link to="/signup" className="text-accent-text underline underline-offset-4">
          Create a workspace
        </Link>
      </p>
    </AuthLayout>
  );
}

export function Signup() {
  const form = useAuthForm("/auth/signup");
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return (
    <AuthLayout title="Create your workspace">
      <form
        className="grid grid-cols-1 gap-3"
        onSubmit={(e) => form.submit(e, { captcha_token: form.captcha, timezone })}
      >
        <Notice>{form.notice}</Notice>
        <Field label="Business name" name="workspace_name" maxLength={80} required error={form.error?.fields.workspace_name} />
        <Field label="Your name" name="name" autoComplete="name" maxLength={80} required error={form.error?.fields.name} />
        <Field label="Work email" name="email" type="email" autoComplete="email" required error={form.error?.fields.email} />
        <Field label="Password" name="password" type="password" autoComplete="new-password" required hint="At least 12 characters. A short sentence works well." error={form.error?.fields.password} />
        <Trap />
        {form.check}
        <Button type="submit" busy={form.busy}>
          Create workspace
        </Button>
      </form>
      <p className="mt-6">
        Already have one?{" "}
        <Link to="/login" className="text-accent-text underline underline-offset-4">
          Sign in
        </Link>
      </p>
    </AuthLayout>
  );
}

export function AcceptInvite() {
  // The token sits after "#", which the browser never sends to a server.
  const token = useLocation().hash.slice(1);
  const form = useAuthForm("/invites/accept");
  const invite = useQuery({
    queryKey: ["invite", token],
    queryFn: () =>
      api<{ email: string; role: Role; workspace_name: string }>("/invites/lookup", "POST", { token }),
    enabled: !!token,
    retry: false,
  });

  if (token && invite.isPending) return <Loading />;
  if (!invite.data) {
    return (
      <AuthLayout title="Invitation">
        <Notice>{invite.error?.message ?? "This invitation is not valid. Ask for a new one."}</Notice>
        <p className="mt-6">
          <Link to="/login" className="text-accent-text underline underline-offset-4">
            Go to sign in
          </Link>
        </p>
      </AuthLayout>
    );
  }
  return (
    <AuthLayout title={`Join ${invite.data.workspace_name}`}>
      <p className="mb-4 wrap-anywhere text-quiet">
        {invite.data.email} · {ROLE_NAMES[invite.data.role]}
      </p>
      <form className="grid grid-cols-1 gap-3" onSubmit={(e) => form.submit(e, { token })}>
        <Notice>{form.notice}</Notice>
        <Field label="Your name" name="name" autoComplete="name" maxLength={80} required error={form.error?.fields.name} />
        <Field label="Choose a password" name="password" type="password" autoComplete="new-password" required hint="At least 12 characters. A short sentence works well." error={form.error?.fields.password} />
        <Button type="submit" busy={form.busy}>
          Join workspace
        </Button>
      </form>
    </AuthLayout>
  );
}

export function ResetPassword() {
  // The token sits after "#", which the browser never sends to a server.
  const token = useLocation().hash.slice(1);
  const [done, setDone] = useState(false);
  const link = useQuery({
    queryKey: ["reset", token],
    queryFn: () => api<{ email: string }>("/resets/lookup", "POST", { token }),
    enabled: !!token,
    retry: false,
  });
  const save = useMutation({
    mutationFn: (password: string) => api("/resets/accept", "POST", { token, password }),
    onSuccess: () => setDone(true),
  });
  const error = save.error as ApiError | null;
  const signIn = (
    <p className="mt-6">
      <Link to="/login" className="text-accent-text underline underline-offset-4">
        Go to sign in
      </Link>
    </p>
  );

  if (done) {
    return (
      <AuthLayout title="Password changed">
        <p>Sign in with your new password. Other devices have been signed out.</p>
        {signIn}
      </AuthLayout>
    );
  }
  if (token && link.isPending) return <Loading />;
  if (!link.data) {
    return (
      <AuthLayout title="Reset password">
        <Notice>{link.error?.message ?? "This link is not valid. Ask for a new one."}</Notice>
        {signIn}
      </AuthLayout>
    );
  }
  return (
    <AuthLayout title="Choose a new password">
      <p className="mb-4 wrap-anywhere text-quiet">{link.data.email}</p>
      <form
        className="grid grid-cols-1 gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate(String(new FormData(e.currentTarget).get("password")));
        }}
      >
        <Notice>{error && !error.fields.password ? error.message : null}</Notice>
        <Field label="New password" name="password" type="password" autoComplete="new-password" required hint="At least 12 characters. A short sentence works well." error={error?.fields.password} />
        <Button type="submit" busy={save.isPending}>
          Save password
        </Button>
      </form>
    </AuthLayout>
  );
}
