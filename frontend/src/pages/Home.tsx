import { Link } from "react-router-dom";
import { Card, PageTitle } from "../components/ui";
import type { Me } from "../lib/api";

export function Home({ me }: { me: Me }) {
  const founder = me.role === "founder";
  return (
    <>
      <PageTitle title={`Hello, ${me.name}`}>
        Your workspace is set up. Commands arrive in the next phase.
      </PageTitle>
      <div className="grid grid-cols-1 gap-4">
        <Card title="What you can do now">
          <ul className="list-disc space-y-2 pl-5">
            <li>
              <Link to="/team" className="text-accent-text underline underline-offset-4">
                {founder ? "Invite your team and set their roles" : "See your team"}
              </Link>
            </li>
            <li>
              <Link to="/account" className="text-accent-text underline underline-offset-4">
                Change your password
              </Link>
            </li>
          </ul>
        </Card>
        <Card title="Not built yet">
          <p className="text-quiet">Typed and spoken commands, tasks, and connections to Notion, Slack and Calendar.</p>
        </Card>
      </div>
    </>
  );
}
