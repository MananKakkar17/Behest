import { useMutation } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import {
  type Action,
  api,
  ApiError,
  type CommandResult,
  type Destinations,
  type Member,
  type TaskItem,
  type TaskStatus,
  type Team,
} from "../lib/api";
import { Button, Field, Notice, Select } from "./ui";

const HEADINGS = { create_task: "New task", create_followup: "Follow-up", update_task: "Change", undo: "Undo" };

/** What a card was about, in a few words, once it has been decided. */
function summary(action: Action, title?: string) {
  if (action.type === "create_task") return title || "Untitled task";
  if (action.type === "create_followup") return "Follow-up";
  if (action.type === "update_task") return action.about ? `Change to “${action.about}”` : "Change to a task";
  return action.about ? `Undo ${action.about}` : "Undo";
}

/** One thing Behest proposes to do. Nothing happens until Approve is pressed. */
export function ActionCard({
  action,
  number,
  parent,
  teams,
  members,
  tasks,
  destinations,
  onDecided,
}: {
  action: Action;
  number: number;
  parent?: Action;
  teams: Team[];
  members: Member[];
  tasks: TaskItem[];
  destinations?: Destinations;
  onDecided: (result: CommandResult) => void;
}) {
  const [card, setCard] = useState(action.payload);
  const decide = useMutation({
    mutationFn: (approve: boolean) =>
      api<CommandResult>(
        `/actions/${action.id}/${approve ? "approve" : "reject"}`,
        "POST",
        approve ? card : undefined,
      ),
    onSuccess: onDecided,
  });
  const takeBack = useMutation({
    mutationFn: () => api<CommandResult>(`/actions/${action.id}/undo`, "POST"),
    onSuccess: onDecided,
  });
  const error = decide.error as ApiError | null;
  const fields = error?.fields ?? {};
  const task = action.type === "create_task";
  const blocked = parent !== undefined && parent.state !== "approved";
  const heading = `${HEADINGS[action.type]} ${number}`;
  const set = (change: Partial<Action["payload"]>) => setCard((c) => ({ ...c, ...change }));
  // Approving can reach other people, so the card says where it will go before it is pressed.
  const places = (task && destinations?.teams[card.team_id ?? ""]) || [];

  if (action.state !== "pending") {
    return (
      <article aria-label={heading} className="grid grid-cols-1 gap-2 rounded-lg border border-line px-4 py-3">
        <p className="wrap-anywhere">
          <span className="font-semibold">
            {action.undone ? "Undone" : action.state === "approved" ? "Approved" : "Rejected"}:
          </span>{" "}
          {summary(action, card.title)}
        </p>
        <Notice>{takeBack.error?.message}</Notice>
        {action.can_undo && (
          <Button tone="secondary" className="justify-self-start" busy={takeBack.isPending} onClick={() => takeBack.mutate()}>
            Undo
          </Button>
        )}
      </article>
    );
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    decide.mutate(true);
  }

  return (
    <article aria-label={heading} className="rounded-lg border border-field-line bg-paper p-4">
      <h3 className="mb-3 font-semibold">{heading}</h3>
      {action.notes.length > 0 && (
        <ul className="mb-3 list-disc pl-5 text-accent-text">
          {action.notes.map((note) => (
            <li key={note} className="wrap-anywhere">
              {note}
            </li>
          ))}
        </ul>
      )}
      <form onSubmit={submit} noValidate className="grid grid-cols-1 gap-3">
        <Notice>{error && Object.keys(fields).length === 0 ? error.message : null}</Notice>
        {task && (
          <>
            <Field label="Title" value={card.title} maxLength={200} error={fields.title} onChange={(e) => set({ title: e.target.value })} />
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Select label="Team" value={card.team_id ?? ""} error={fields.team_id} onChange={(e) => set({ team_id: e.target.value || null })}>
                <option value="">Choose a team</option>
                {teams.map((team) => (
                  <option key={team.id} value={team.id}>
                    {team.name}
                  </option>
                ))}
              </Select>
              <Select label="Assigned to" value={card.assignee_id ?? ""} error={fields.assignee_id} onChange={(e) => set({ assignee_id: e.target.value || null })}>
                <option value="">Nobody yet</option>
                {members.map((member) => (
                  <option key={member.id} value={member.id}>
                    {member.name}
                  </option>
                ))}
              </Select>
              <Select label="Priority" value={card.priority} error={fields.priority} onChange={(e) => set({ priority: e.target.value as "low" })}>
                <option value="low">Low</option>
                <option value="medium">Medium</option>
                <option value="high">High</option>
              </Select>
              <Field label="Due date" type="date" value={card.due_date ?? ""} error={fields.due_date} onChange={(e) => set({ due_date: e.target.value || null })} />
            </div>
          </>
        )}
        {action.type === "update_task" && (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Select label="Task" value={card.task_id ?? ""} error={fields.task_id} onChange={(e) => set({ task_id: e.target.value || null })}>
              <option value="">Choose a task</option>
              {tasks.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.title}
                </option>
              ))}
            </Select>
            <Select label="New status" value={card.status ?? ""} error={fields.status} onChange={(e) => set({ status: (e.target.value || null) as TaskStatus | null })}>
              <option value="">No change</option>
              <option value="open">To do</option>
              <option value="in_progress">In progress</option>
              <option value="done">Done</option>
            </Select>
            <Select label="New priority" value={card.priority ?? ""} error={fields.priority} onChange={(e) => set({ priority: (e.target.value || undefined) as "low" | undefined })}>
              <option value="">No change</option>
              <option value="low">Low</option>
              <option value="medium">Medium</option>
              <option value="high">High</option>
            </Select>
            <Field label="New due date" type="date" value={card.due_date ?? ""} error={fields.due_date} onChange={(e) => set({ due_date: e.target.value || null })} />
          </div>
        )}
        {action.type === "undo" && (
          <p className="wrap-anywhere">
            Approving takes back {action.about || "your last approval"}. Copies sent to other tools are
            removed.
          </p>
        )}
        {action.type === "create_followup" && (
          <Field
            label="Follow up on"
            type="date"
            value={card.due_date ?? ""}
            error={fields.due_date}
            hint={blocked ? "Approve its task first." : undefined}
            onChange={(e) => set({ due_date: e.target.value || null })}
          />
        )}
        {places.length > 0 && <p className="wrap-anywhere">Approving also sends this to {places.join(" and ")}.</p>}
        {action.type === "create_followup" && destinations?.calendar && <p>Approving also adds it to the business's Google Calendar.</p>}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" busy={decide.isPending && decide.variables} disabled={blocked || decide.isPending}>
            Approve
          </Button>
          <Button type="button" tone="secondary" disabled={decide.isPending} onClick={() => decide.mutate(false)}>
            Reject
          </Button>
        </div>
      </form>
    </article>
  );
}
