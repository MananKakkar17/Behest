import { useQuery } from "@tanstack/react-query";
import { api, type TaskItem } from "../lib/api";
import { Card, Notice } from "./ui";

const PRIORITY = { low: "Low priority", medium: "Medium priority", high: "High priority" };

const day = (value: string) =>
  new Date(`${value}T00:00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });

export function TaskList() {
  const tasks = useQuery({ queryKey: ["tasks"], queryFn: () => api<TaskItem[]>("/tasks") });
  return (
    <Card title="Tasks">
      <Notice>{tasks.error?.message}</Notice>
      {tasks.data?.length === 0 && <p className="text-quiet">No tasks yet.</p>}
      <ul className="divide-y divide-line">
        {tasks.data?.map((task) => (
          <li key={task.id} className="py-3 first:pt-0 last:pb-0">
            <p className="font-medium wrap-anywhere">{task.title}</p>
            <p className="text-sm text-quiet">
              {[task.team, task.assignee, PRIORITY[task.priority], task.due_date && `Due ${day(task.due_date)}`]
                .filter(Boolean)
                .join(" · ")}
            </p>
          </li>
        ))}
      </ul>
    </Card>
  );
}
