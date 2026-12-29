import { useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { api, type Me, ROLE_NAMES } from "../lib/api";
import { useSetMe } from "../lib/session";
import { Button, Notice } from "./ui";

export function AppShell({ me }: { me: Me }) {
  const setMe = useSetMe();
  const navigate = useNavigate();
  const [failed, setFailed] = useState("");
  const links = [
    { to: "/", label: "Home" },
    { to: "/team", label: "Team" },
    ...(me.permissions.includes("view_audit") ? [{ to: "/activity", label: "Activity" }] : []),
    ...(me.permissions.includes("create_tasks") ? [{ to: "/connections", label: "Connections" }] : []),
    { to: "/account", label: "Account" },
  ];

  async function signOut() {
    try {
      await api("/auth/logout", "POST");
      setMe(null);
      navigate("/login");
    } catch {
      setFailed("Could not sign out. Check your connection and try again.");
    }
  }

  return (
    <div className="min-h-svh md:grid md:grid-cols-[16rem_1fr]">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:bg-surface focus:p-3">
        Skip to content
      </a>
      <header className="flex flex-col gap-4 border-b border-line px-5 py-4 md:border-r md:border-b-0 md:py-8">
        <div>
          <p className="text-xl font-semibold">Behest</p>
          <p className="truncate text-sm text-quiet">{me.workspace_name}</p>
        </div>
        <nav aria-label="Main" className="-mx-3 flex flex-wrap gap-1 md:flex-col">
          {links.map((link) => (
            <NavLink
              key={link.to}
              to={link.to}
              end
              className={({ isActive }) =>
                `rounded-lg px-3 py-2 font-medium whitespace-nowrap ${isActive ? "bg-ink text-paper" : "hover:bg-surface"}`
              }
            >
              {link.label}
            </NavLink>
          ))}
        </nav>
        <div className="flex items-center justify-between gap-3 md:mt-auto md:flex-col md:items-start">
          <p className="min-w-0 text-sm">
            <span className="block truncate font-medium">{me.name}</span>
            <span className="text-quiet">{ROLE_NAMES[me.role]}</span>
          </p>
          <Button tone="secondary" onClick={signOut}>
            Sign out
          </Button>
        </div>
      </header>
      <main id="main" className="min-w-0 px-5 py-8 md:px-10">
        <div className="max-w-3xl">
          <Notice>{failed}</Notice>
          <Outlet />
        </div>
      </main>
    </div>
  );
}
