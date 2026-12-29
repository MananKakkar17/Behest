import { type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, useId } from "react";

const BUTTON = {
  primary: "px-4 bg-accent text-on-accent hover:bg-accent-strong",
  secondary: "px-4 border border-field-line text-ink hover:bg-surface",
  quiet: "text-accent-text underline underline-offset-4 hover:text-accent-strong",
};

export function Button({
  tone = "primary",
  className = "",
  busy = false,
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { tone?: keyof typeof BUTTON; busy?: boolean }) {
  return (
    <button
      {...props}
      disabled={busy || props.disabled}
      className={`min-h-11 rounded-lg font-semibold whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-60 ${BUTTON[tone]} ${className}`}
    >
      {busy ? "Working…" : children}
    </button>
  );
}

const CONTROL =
  "h-11 w-full rounded-lg border border-field-line bg-surface px-3 text-base text-ink aria-invalid:border-accent";

export function Field({
  label,
  hint,
  error,
  ...props
}: InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string; error?: string }) {
  const id = useId();
  return (
    <div className="grid content-start gap-1">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      <input id={id} {...props} aria-invalid={!!error} aria-describedby={`${id}-note`} className={CONTROL} />
      <p id={`${id}-note`} className={`text-sm ${error ? "text-accent-text" : "text-quiet"}`}>
        {error ?? hint}
      </p>
    </div>
  );
}

export function Select({
  label,
  error,
  hideLabel,
  children,
  ...props
}: SelectHTMLAttributes<HTMLSelectElement> & { label: string; error?: string; hideLabel?: boolean }) {
  const id = useId();
  return (
    <div className="grid content-start gap-1">
      <label htmlFor={id} className={hideLabel ? "sr-only" : "font-medium"}>
        {label}
      </label>
      <select id={id} {...props} aria-invalid={!!error} className={CONTROL}>
        {children}
      </select>
      {error && <p className="text-sm text-accent-text">{error}</p>}
    </div>
  );
}

export function Notice({ children }: { children: ReactNode }) {
  if (!children) return null;
  return (
    <p role="alert" className="rounded-lg border border-accent bg-surface px-3 py-2 text-accent-text">
      {children}
    </p>
  );
}

export function Card({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section className="min-w-0 rounded-xl border border-line bg-surface p-5 shadow-card">
      {title && <h2 className="mb-4 text-lg font-semibold">{title}</h2>}
      {children}
    </section>
  );
}

export function PageTitle({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <header className="mb-6">
      <h1 className="text-3xl font-semibold">{title}</h1>
      {children && <p className="mt-2 max-w-prose text-quiet">{children}</p>}
    </header>
  );
}

export function Loading() {
  return (
    <p role="status" className="p-6 text-quiet">
      Loading…
    </p>
  );
}
