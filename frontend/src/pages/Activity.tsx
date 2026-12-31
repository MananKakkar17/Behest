import { useQuery } from "@tanstack/react-query";
import { Card, Loading, Notice, PageTitle } from "../components/ui";
import { api, type AuditEntry } from "../lib/api";

const ACTIONS: Record<string, string> = {
  "workspace.created": "Created the workspace",
  "login.succeeded": "Signed in",
  "task.created": "Created the task",
  "followup.created": "Set a follow-up for",
  "action.rejected": "Rejected a card",
  "task.updated": "Changed the task",
  "action.undone": "Undid",
  "removal.failed": "Could not remove, so remove it yourself:",
  "password.link_created": "Made a password reset link for",
  "password.reset": "Reset their password",
  "two_step.enabled": "Turned on two-step login",
  "two_step.disabled": "Turned off two-step login",
  "two_step.backup_used": "Signed in with a backup code",
  "account.erased": "Deleted their account",
  "connection.added": "Connected a key for",
  "connection.removed": "Removed the key for",
  "agent.connected": "Created the assistant token",
  "agent.disconnected": "Removed the assistant token",
  "integration.added": "Connected",
  "integration.signed_in": "Signed in to",
  "integration.changed": "Changed what is sent to",
  "integration.removed": "Disconnected",
  "delivery.retried": "Asked to send again to",
  "login.failed": "Wrong password for this account",
  "password.changed": "Changed their password",
  "invite.created": "Invited",
  "invite.revoked": "Cancelled the invitation for",
  "invite.accepted": "Joined the workspace",
  "member.updated": "Changed access for",
};

export function Activity() {
  const log = useQuery({ queryKey: ["audit"], queryFn: () => api<AuditEntry[]>("/audit") });
  if (log.isPending) return <Loading />;
  if (log.error) return <Notice>{log.error.message}</Notice>;
  return (
    <>
      <PageTitle title="Activity">The latest 100 events. This record cannot be edited.</PageTitle>
      <Card>
        <ul className="divide-y divide-line">
          {log.data.map((entry) => (
            <li key={entry.id} className="py-3 first:pt-0 last:pb-0">
              <p className="wrap-anywhere">
                <span className="font-medium">{entry.actor}</span>: {ACTIONS[entry.action] ?? entry.action}{" "}
                {entry.action !== "workspace.created" && entry.action !== "invite.accepted" && entry.action !== "password.reset" && entry.target}
              </p>
              <p className="text-sm text-quiet">{new Date(entry.created_at).toLocaleString()}</p>
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}
