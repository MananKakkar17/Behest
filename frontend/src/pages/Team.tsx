import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useRef, useState } from "react";
import { Button, Card, Field, Loading, Notice, PageTitle, Select } from "../components/ui";
import { api, ApiError, type Invite, type Me, type Member, ROLE_NAMES, type Role, type Team as TeamType } from "../lib/api";

const INVITE_ROLES: Role[] = ["member", "team_lead", "finance"];

export function Team({ me }: { me: Me }) {
  const founder = me.permissions.includes("manage_members");
  const client = useQueryClient();
  const members = useQuery({ queryKey: ["members"], queryFn: () => api<Member[]>("/members") });
  const teams = useQuery({ queryKey: ["teams"], queryFn: () => api<TeamType[]>("/teams") });
  const update = useMutation({
    mutationFn: ({ id, ...body }: { id: string; role?: Role; team_id?: string | null; is_active?: boolean }) =>
      api(`/members/${id}`, "PATCH", body),
    onSettled: () => client.invalidateQueries({ queryKey: ["members"] }),
  });
  const confirm = useRef<HTMLDialogElement>(null);
  const [leaving, setLeaving] = useState<Member>();
  const [reset, setReset] = useState<{ name: string; link: string }>();
  const [copied, setCopied] = useState(false);
  const resetLink = useMutation({
    mutationFn: (member: Member) => api<{ link: string }>(`/members/${member.id}/reset-link`, "POST"),
    onSuccess: ({ link }, member) => {
      setCopied(false);
      setReset({ name: member.name, link });
    },
  });

  if (members.isPending || teams.isPending) return <Loading />;
  if (members.error || teams.error) return <Notice>{(members.error ?? teams.error)!.message}</Notice>;

  return (
    <>
      <PageTitle title="Team">
        {founder ? "Changing someone's access signs them out." : "The people you work with."}
      </PageTitle>
      <div className="grid grid-cols-1 gap-4">
        <Notice>{update.error?.message ?? resetLink.error?.message}</Notice>
        <Card title="Members">
          <ul className="divide-y divide-line">
            {members.data.map((member) => (
              <li key={member.id} className="grid grid-cols-1 gap-3 py-3 first:pt-0 last:pb-0">
                <div className="min-w-0">
                  <p className="font-medium wrap-anywhere">
                    {member.name}
                    {member.is_active === false && <span className="text-accent-text"> (deactivated)</span>}
                  </p>
                  <p className="text-sm wrap-anywhere text-quiet">
                    {[ROLE_NAMES[member.role], member.team?.name, member.email].filter(Boolean).join(" · ")}
                  </p>
                </div>
                {founder && member.role !== "founder" && (
                  <div className="flex flex-wrap items-center gap-2">
                    <Select
                      label={`Role for ${member.name}`}
                      hideLabel
                      value={member.role}
                      onChange={(e) => {
                        const role = e.target.value as Role;
                        const team_id = member.team?.id ?? teams.data[0]?.id;
                        update.mutate({ id: member.id, role, team_id });
                      }}
                    >
                      {INVITE_ROLES.map((role) => (
                        <option key={role} value={role}>
                          {ROLE_NAMES[role]}
                        </option>
                      ))}
                    </Select>
                    <Select
                      label={`Team for ${member.name}`}
                      hideLabel
                      value={member.team?.id ?? ""}
                      onChange={(e) => update.mutate({ id: member.id, team_id: e.target.value || null })}
                    >
                      <option value="">No team</option>
                      {teams.data.map((team) => (
                        <option key={team.id} value={team.id}>
                          {team.name}
                        </option>
                      ))}
                    </Select>
                    <Button
                      tone="secondary"
                      onClick={() => {
                        if (member.is_active === false) update.mutate({ id: member.id, is_active: true });
                        else {
                          setLeaving(member);
                          confirm.current?.showModal();
                        }
                      }}
                    >
                      {member.is_active === false ? "Reactivate" : "Deactivate"}
                    </Button>
                    {member.is_active !== false && (
                      <Button tone="quiet" onClick={() => resetLink.mutate(member)}>
                        Reset password
                      </Button>
                    )}
                  </div>
                )}
              </li>
            ))}
          </ul>
          {reset && (
            <div className="mt-4 grid grid-cols-1 gap-2 rounded-lg border border-field-line p-3">
              <p className="font-medium">Send this to {reset.name} yourself. It works once, for 1 hour.</p>
              <code className="font-mono text-sm break-all" data-testid="reset-link">
                {reset.link}
              </code>
              <Button
                tone="secondary"
                className="justify-self-start"
                onClick={() => navigator.clipboard.writeText(reset.link).then(() => setCopied(true))}
              >
                {copied ? "Copied" : "Copy link"}
              </Button>
            </div>
          )}
        </Card>
        {founder && <Invites teams={teams.data} />}
      </div>

      <dialog ref={confirm} className="m-auto max-w-sm rounded-xl bg-surface p-6 text-ink" aria-labelledby="leaving">
        <h2 id="leaving" className="text-lg font-semibold">
          Deactivate {leaving?.name}?
        </h2>
        <p className="mt-2 text-quiet">They are signed out and cannot sign in until you reactivate them.</p>
        <form method="dialog" className="mt-5 flex flex-wrap justify-end gap-2">
          <Button tone="secondary">Keep active</Button>
          <Button onClick={() => leaving && update.mutate({ id: leaving.id, is_active: false })}>
            Deactivate
          </Button>
        </form>
      </dialog>
    </>
  );
}

function Invites({ teams }: { teams: TeamType[] }) {
  const client = useQueryClient();
  const [role, setRole] = useState<Role>("member");
  const [link, setLink] = useState("");
  const [copied, setCopied] = useState(false);
  const invites = useQuery({ queryKey: ["invites"], queryFn: () => api<Invite[]>("/invites") });
  const refresh = () => client.invalidateQueries({ queryKey: ["invites"] });
  const create = useMutation({
    mutationFn: (body: object) => api<Invite & { link: string }>("/invites", "POST", body),
    onSuccess: (invite) => {
      setLink(invite.link);
      setCopied(false);
      return refresh();
    },
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api(`/invites/${id}`, "DELETE"),
    onSuccess: () => {
      setLink("");
      return refresh();
    },
  });
  const error = create.error as ApiError | null;
  const usualTeam = (teams.find((t) => t.name === (role === "finance" ? "Finance" : "Marketing")) ?? teams[0])?.id;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    create.mutate(
      { email: values.get("email"), role, team_id: values.get("team_id") || null },
      { onSuccess: () => form.reset() },
    );
  }

  return (
    <Card title="Invite someone">
      <form onSubmit={submit} className="grid grid-cols-1 gap-3">
        <Notice>{error?.message}</Notice>
        <Field label="Email" name="email" type="email" required />
        <div className="grid gap-3 sm:grid-cols-2">
          <Select label="Role" value={role} onChange={(e) => setRole(e.target.value as Role)}>
            {INVITE_ROLES.map((r) => (
              <option key={r} value={r}>
                {ROLE_NAMES[r]}
              </option>
            ))}
          </Select>
          <Select key={role} label="Team" name="team_id" defaultValue={usualTeam}>
            <option value="">No team</option>
            {teams.map((team) => (
              <option key={team.id} value={team.id}>
                {team.name}
              </option>
            ))}
          </Select>
        </div>
        <Button type="submit" busy={create.isPending} className="justify-self-start">
          Create invitation link
        </Button>
      </form>

      {link && (
        <div className="mt-4 grid grid-cols-1 gap-2 rounded-lg border border-field-line p-3">
          <p className="font-medium">Send this link yourself. It works once, for 3 days.</p>
          <code className="font-mono text-sm break-all" data-testid="invite-link">
            {link}
          </code>
          <Button
            tone="secondary"
            className="justify-self-start"
            onClick={() => navigator.clipboard.writeText(link).then(() => setCopied(true))}
          >
            {copied ? "Copied" : "Copy link"}
          </Button>
        </div>
      )}

      {!!invites.data?.length && (
        <>
          <h3 className="mt-6 mb-2 font-semibold">Waiting to be accepted</h3>
          <ul className="divide-y divide-line">
            {invites.data.map((invite) => (
              <li key={invite.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span className="min-w-0 wrap-anywhere">
                  {invite.email} <span className="text-sm text-quiet">{ROLE_NAMES[invite.role]}</span>
                </span>
                <Button tone="quiet" onClick={() => revoke.mutate(invite.id)}>
                  Cancel invitation
                </Button>
              </li>
            ))}
          </ul>
        </>
      )}
    </Card>
  );
}
