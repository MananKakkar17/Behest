import { Link } from "react-router-dom";
import { Commands } from "../components/Commands";
import { TaskList } from "../components/TaskList";
import { PageTitle } from "../components/ui";
import type { Me } from "../lib/api";

export function Home({ me }: { me: Me }) {
  const creator = me.permissions.includes("create_tasks");
  return (
    <>
      <PageTitle title={`Hello, ${me.name}`}>
        {creator && "Say or type what you need. Check the cards. Approve."}
        {me.role === "member" && "Your work shows up here."}
        {me.role === "finance" && "Bills and payments that need you."}
      </PageTitle>
      <div className="grid grid-cols-1 gap-4">
        {creator && <Commands me={me} />}
        <TaskList me={me} />
        <p>
          <Link to="/team" className="text-accent-text underline underline-offset-4">
            {me.role === "founder" ? "Invite your team and set their roles" : "See your team"}
          </Link>
        </p>
      </div>
    </>
  );
}
