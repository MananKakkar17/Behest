import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { api, ApiError, type Me, type Member, type TaskItem, type Team } from "../lib/api";
import { Button, Card, Field, Notice, Select } from "./ui";

const PRIORITY = { low: "Low priority", medium: "Medium priority", high: "High priority" };
const STATUS = { open: "To do", in_progress: "In progress", done: "Done" };

const day = (value: string) =>
  new Date(`${value}T00:00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
const money = (value: string) => Number(value).toLocaleString("en-IN", { minimumFractionDigits: 2 });

function useSave(task: TaskItem) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (changes: object) => api<TaskItem>(`/tasks/${task.id}`, "PATCH", changes),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["audit"] });
      return client.invalidateQueries({ queryKey: ["tasks"] });
    },
  });
}

/** The tasks this person may see, with the changes their role may make. The server decides both. */
export function TaskList({ me }: { me: Me }) {
  const finance = me.role === "finance";
  const founder = me.role === "founder";
  const [show, setShow] = useState("active");
  const [team, setTeam] = useState("");
  const query = new URLSearchParams({ show, ...(team && { team_id: team }) }).toString();
  const tasks = useQuery({
    queryKey: ["tasks", query],
    queryFn: () => api<TaskItem[]>(`/tasks?${query}`),
    placeholderData: (previous) => previous,
    // While something is on its way, look again shortly. A send that is waiting to retry is left alone.
    refetchInterval: (query) =>
      query.state.data?.some((task) =>
        task.deliveries?.some((d) => (d.state === "pending" || d.state === "sending") && !d.error),
      )
        ? 2000
        : false,
  });
  const teams = useQuery({ queryKey: ["teams"], queryFn: () => api<Team[]>("/teams"), enabled: !finance });
  const members = useQuery({ queryKey: ["members"], queryFn: () => api<Member[]>("/members"), enabled: !finance });

  return (
    <Card title={finance ? "Payments" : "Tasks"}>
      <div className="mb-4 flex flex-wrap gap-2">
        <Select label="Show" hideLabel value={show} onChange={(e) => setShow(e.target.value)}>
          <option value="active">Unfinished</option>
          <option value="done">Finished</option>
          <option value="all">Everything</option>
        </Select>
        {founder && (
          <Select label="Team shown" hideLabel value={team} onChange={(e) => setTeam(e.target.value)}>
            <option value="">All teams</option>
            {teams.data?.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </Select>
        )}
      </div>
      <Notice>{tasks.error?.message}</Notice>
      {tasks.data?.length === 0 && (
        <p className="text-quiet">{show === "active" && !team ? "No tasks yet." : "Nothing matches."}</p>
      )}
      <ul className="divide-y divide-line">
        {tasks.data?.map((task) => (
          <li key={task.id} aria-label={task.title} className="py-3 first:pt-0 last:pb-0">
            {finance ? (
              <Payment task={task} />
            ) : (
              <Row task={task} teams={teams.data ?? []} members={members.data ?? []} me={me} />
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

function Dates({ task }: { task: TaskItem }) {
  if (!task.overdue) return null;
  return <p className="text-sm font-semibold text-accent-text">Overdue</p>;
}

const SENT = {
  pending: "waiting to send",
  sending: "sending",
  done: "sent",
  failed: "not sent",
  unknown: "may not have arrived",
};

/** Where copies of a task went, said in words, with a way to send again. */
function Sent({ task, canRetry }: { task: TaskItem; canRetry: boolean }) {
  const client = useQueryClient();
  const retry = useMutation({
    mutationFn: (id: string) => api(`/deliveries/${id}/retry`, "POST"),
    onSuccess: () => client.invalidateQueries({ queryKey: ["tasks"] }),
  });
  if (!task.deliveries?.length) return null;
  return (
    <>
      <Notice>{retry.error?.message}</Notice>
      <ul className="text-sm">
        {task.deliveries.map((d) => (
          <li key={d.id} className="flex flex-wrap items-center gap-x-3 wrap-anywhere">
            <span className={d.state === "failed" || d.state === "unknown" ? "text-accent-text" : "text-quiet"}>
              {d.target}: {SENT[d.state]}. {d.error}
            </span>
            {d.url && (
              <a href={d.url} target="_blank" rel="noreferrer" className="text-accent-text underline underline-offset-4">
                Open {d.target}
              </a>
            )}
            {canRetry && (d.state === "failed" || d.state === "unknown") && (
              <Button tone="quiet" aria-label={`Send again to ${d.target}`} onClick={() => retry.mutate(d.id)}>
                Send again
              </Button>
            )}
          </li>
        ))}
      </ul>
    </>
  );
}

function Payment({ task }: { task: TaskItem }) {
  const save = useSave(task);
  const paid = task.payment_status === "paid";
  const facts = [
    task.amount !== null && `Amount ${money(task.amount)}`,
    task.vendor,
    task.due_date && `Due ${day(task.due_date)}`,
    STATUS[task.status],
    paid ? "Paid" : "Not paid",
  ];
  return (
    <div className="grid grid-cols-1 gap-2">
      <div>
        <p className="font-medium wrap-anywhere">{task.title}</p>
        <p className="text-sm text-quiet wrap-anywhere">{facts.filter(Boolean).join(" · ")}</p>
        <Dates task={task} />
      </div>
      <Notice>{save.error?.message}</Notice>
      <Button
        tone="secondary"
        busy={save.isPending}
        className="justify-self-start"
        onClick={() => save.mutate({ payment_status: paid ? "unpaid" : "paid" })}
      >
        {paid ? "Mark as not paid" : "Mark as paid"}
      </Button>
    </div>
  );
}

function Row({ task, teams, members, me }: { task: TaskItem; teams: Team[]; members: Member[]; me: Me }) {
  const save = useSave(task);
  const [editing, setEditing] = useState(false);
  const canEdit = task.editable.includes("title");
  const facts = [
    task.team,
    task.assignee,
    task.priority && PRIORITY[task.priority],
    task.due_date && `Due ${day(task.due_date)}`,
    ...(task.followups ?? []).map((date) => `Follow up ${day(date)}`),
    task.amount !== null && `Amount ${money(task.amount)}${task.payment_status === "paid" ? ", paid" : ""}`,
    task.vendor,
  ];

  return (
    <div className="grid grid-cols-1 gap-2">
      <div>
        <p className="font-medium wrap-anywhere">{task.title}</p>
        <p className="text-sm text-quiet wrap-anywhere">{facts.filter(Boolean).join(" · ")}</p>
        <Dates task={task} />
      </div>
      <Sent task={task} canRetry={me.role === "founder" || me.role === "team_lead"} />
      <Notice>{!editing && save.error?.message}</Notice>
      <div className="flex flex-wrap items-center gap-3">
        <div className="w-40">
          <Select
            label={`Status of ${task.title}`}
            hideLabel
            value={task.status}
            disabled={save.isPending}
            onChange={(e) => save.mutate({ status: e.target.value })}
          >
            {Object.entries(STATUS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </div>
        {canEdit && !editing && (
          <Button tone="quiet" aria-label={`Edit ${task.title}`} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )}
      </div>
      {editing && (
        <Editor
          task={task}
          teams={teams}
          // The server enforces this too; a team lead can only assign inside their team.
          members={members.filter((m) => m.is_active !== false && (me.role === "founder" || m.team?.id === me.team?.id))}
          close={() => setEditing(false)}
        />
      )}
    </div>
  );
}

function Editor({ task, teams, members, close }: { task: TaskItem; teams: Team[]; members: Member[]; close: () => void }) {
  const save = useSave(task);
  const [changes, setChanges] = useState<Partial<TaskItem>>({});
  const now = { ...task, ...changes };
  const set = (change: Partial<TaskItem>) => setChanges((c) => ({ ...c, ...change }));
  const can = (field: string) => task.editable.includes(field);
  const error = save.error as ApiError | null;
  const fields = error?.fields ?? {};

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate(changes, { onSuccess: close });
  }

  return (
    <form onSubmit={submit} noValidate className="grid grid-cols-1 gap-3 rounded-lg border border-field-line bg-paper p-4">
      <Notice>{error && Object.keys(fields).length === 0 ? error.message : null}</Notice>
      <Field label="Title" value={now.title} maxLength={200} error={fields.title} onChange={(e) => set({ title: e.target.value })} />
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {can("team_id") && (
          <Select label="Team" value={now.team_id} error={fields.team_id} onChange={(e) => set({ team_id: e.target.value })}>
            {teams.map((team) => (
              <option key={team.id} value={team.id}>
                {team.name}
              </option>
            ))}
          </Select>
        )}
        <Select label="Assigned to" value={now.assignee_id ?? ""} error={fields.assignee_id} onChange={(e) => set({ assignee_id: e.target.value || null })}>
          <option value="">Nobody yet</option>
          {members.map((member) => (
            <option key={member.id} value={member.id}>
              {member.name}
            </option>
          ))}
        </Select>
        <Select label="Priority" value={now.priority} error={fields.priority} onChange={(e) => set({ priority: e.target.value as "low" })}>
          <option value="low">Low</option>
          <option value="medium">Medium</option>
          <option value="high">High</option>
        </Select>
        <Field label="Due date" type="date" value={now.due_date ?? ""} error={fields.due_date} onChange={(e) => set({ due_date: e.target.value || null })} />
        <Field label="Amount" type="number" min="0" step="0.01" inputMode="decimal" value={now.amount ?? ""} error={fields.amount} onChange={(e) => set({ amount: e.target.value || null })} />
        <Field label="Vendor" value={now.vendor} maxLength={120} error={fields.vendor} onChange={(e) => set({ vendor: e.target.value })} />
        {can("payment_status") && (
          <Select label="Payment" value={now.payment_status} error={fields.payment_status} onChange={(e) => set({ payment_status: e.target.value as "paid" })}>
            <option value="unpaid">Not paid</option>
            <option value="paid">Paid</option>
          </Select>
        )}
      </div>
      <label className="flex min-h-11 items-center gap-3">
        <input type="checkbox" className="size-5 accent-accent" checked={now.for_finance ?? false} onChange={(e) => set({ for_finance: e.target.checked })} />
        Show to finance even without an amount
      </label>
      <Field label="Private notes" value={now.notes ?? ""} maxLength={2000} error={fields.notes} hint="Finance never sees these." onChange={(e) => set({ notes: e.target.value })} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" busy={save.isPending}>
          Save
        </Button>
        <Button type="button" tone="secondary" onClick={close}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
