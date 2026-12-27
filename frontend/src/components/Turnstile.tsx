import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api } from "../lib/api";

type TurnstileApi = {
  render: (el: HTMLElement, options: Record<string, unknown>) => string;
  remove: (id: string) => void;
};
declare global {
  interface Window {
    turnstile?: TurnstileApi;
  }
}

const SRC = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";

function loadScript(): Promise<void> {
  if (window.turnstile) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = SRC;
    script.onload = () => resolve();
    script.onerror = () => {
      script.remove();
      reject();
    };
    document.head.append(script);
  });
}

/** The "I am human" check. Draws nothing when the server has no site key. Change `key` to reset. */
export function Turnstile({ onToken }: { onToken: (token: string | undefined) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const config = useQuery({
    queryKey: ["config"],
    queryFn: () => api<{ captcha_site_key: string | null }>("/auth/config"),
    staleTime: Infinity,
  });
  const siteKey = config.data?.captcha_site_key;

  useEffect(() => {
    if (!siteKey) return;
    let widget: string | undefined;
    let cancelled = false;
    loadScript()
      .then(() => {
        if (cancelled || !box.current || !window.turnstile) return;
        widget = window.turnstile.render(box.current, {
          sitekey: siteKey,
          theme: "light",
          // The wide widget needs 300px; the narrowest phones get the small one.
          size: box.current.clientWidth < 300 ? "compact" : "flexible",
          callback: onToken,
          "expired-callback": () => onToken(undefined),
        });
      })
      .catch(() => onToken(undefined));
    return () => {
      cancelled = true;
      if (widget) window.turnstile?.remove(widget);
    };
  }, [siteKey, onToken]);

  return siteKey ? <div ref={box} /> : null;
}
