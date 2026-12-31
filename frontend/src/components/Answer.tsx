import type { CommandResult } from "../lib/api";
import { day } from "../lib/format";

const STATUS = { open: "To do", in_progress: "In progress", done: "Done" };
const PRIORITY = { low: "Low", medium: "Medium", high: "High" };

/** The reply to "what's on my list?". Urgency is written in words, not only shown in colour. */
export function Answer({ answer }: { answer: NonNullable<CommandResult["answer"]> }) {
  if (answer.tasks.length === 0) return <p className="text-quiet">Nothing on the list for that.</p>;
  return (
    <div className="mb-3">
      <ol aria-label="Your list" className="list-decimal divide-y divide-line pl-6">
        {answer.tasks.map((task) => (
          <li key={task.id} className="py-2">
            <p className="font-medium wrap-anywhere">{task.title}</p>
            <p className="text-sm text-quiet wrap-anywhere">
              {task.overdue && <span className="font-semibold text-accent-text">Overdue · </span>}
              {[
                task.team,
                `${PRIORITY[task.priority]} priority`,
                STATUS[task.status],
                task.due_date && `Due ${day(task.due_date)}`,
                task.assignee,
              ]
                .filter(Boolean)
                .join(" · ")}
            </p>
          </li>
        ))}
      </ol>
      {answer.more > 0 && <p className="mt-2 text-quiet">And {answer.more} more. The task list below has them all.</p>}
    </div>
  );
}
