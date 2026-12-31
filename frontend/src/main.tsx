import "@fontsource-variable/inter";
import "@fontsource/inconsolata"; // its zero is slashed
import "./styles/index.css";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { Button, Loading, Notice } from "./components/ui";
import { useMe } from "./lib/session";
import { Account } from "./pages/Account";
import { Activity } from "./pages/Activity";
import { AcceptInvite, Login, ResetPassword, Signup } from "./pages/Auth";
import { Connections } from "./pages/Connections";
import { Home } from "./pages/Home";
import { Privacy } from "./pages/Privacy";
import { Team } from "./pages/Team";

const client = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: true } } });

// Hiding a screen here is only for tidiness. The server checks every request itself.
function App() {
  const me = useMe();
  if (me.isPending) return <Loading />;
  if (me.isError) {
    return (
      <div className="grid gap-3 p-6">
        <Notice>{me.error.message}</Notice>
        <Button className="justify-self-start" onClick={() => me.refetch()}>
          Try again
        </Button>
      </div>
    );
  }
  const user = me.data;
  if (!user) {
    return (
      <Routes>
        <Route path="/signup" element={<Signup />} />
        <Route path="/invite" element={<AcceptInvite />} />
        <Route path="/login" element={<Login />} />
        <Route path="/reset" element={<ResetPassword />} />
        <Route path="/privacy" element={<Privacy />} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    );
  }
  return (
    <Routes>
      <Route path="/privacy" element={<Privacy />} />
      <Route path="/reset" element={<ResetPassword />} />
      <Route element={<AppShell me={user} />}>
        <Route path="/" element={<Home me={user} />} />
        <Route path="/team" element={<Team me={user} />} />
        <Route path="/account" element={<Account me={user} />} />
        {user.permissions.includes("create_tasks") && (
          <Route path="/connections" element={<Connections me={user} />} />
        )}
        {user.permissions.includes("view_audit") && <Route path="/activity" element={<Activity />} />}
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
