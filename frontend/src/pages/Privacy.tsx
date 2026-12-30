import { type ReactNode } from "react";
import { Link } from "react-router-dom";

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-8">
      <h2 className="mb-2 text-lg font-semibold">{title}</h2>
      {children}
    </section>
  );
}

const List = ({ children }: { children: ReactNode }) => <ul className="ml-5 grid list-disc gap-1">{children}</ul>;

/** What is kept and where it goes. Keep it true: change it whenever the data does. */
export function Privacy() {
  return (
    <main className="min-h-svh px-6 py-10">
      <div className="mx-auto max-w-prose">
        <Link to="/" className="text-accent-text underline underline-offset-4">
          Back to Behest
        </Link>
        <h1 className="mt-4 text-3xl font-semibold">Privacy</h1>
        <p className="mt-2 text-quiet">Behest is a student portfolio project. Please use made-up data.</p>

        <Part title="What Behest keeps">
          <List>
            <li>Your name, email, role and team. Your password only as an Argon2 hash.</li>
            <li>The words of your commands, the cards, tasks and follow-ups.</li>
            <li>A record of who did what, which the app cannot edit.</li>
            <li>Keys and tokens your business adds, encrypted.</li>
            <li>Failed sign-ins, with the email and network address, to slow down password guessing.</li>
          </List>
        </Part>

        <Part title="Voice">
          <p>
            A recording goes to Behest, then to Groq to be turned into text. Behest does not save the
            recording.
          </p>
        </Part>

        <Part title="Where your words go">
          <List>
            <li>
              Groq reads what you say or type, with your team names. Groq says it does not keep this by default,
              but may log it for up to 30 days to fix errors or stop abuse.
            </li>
            <li>
              Notion, Slack and Google Calendar get task titles, dates, priority, status and who the task is
              for, only if your founder connects them. Notes and amounts are not sent.
            </li>
            <li>An assistant you connect yourself can read the tasks you can see.</li>
            <li>Cloudflare checks that a person, not a bot, is signing up.</li>
          </List>
        </Part>

        <Part title="Cookies and tracking">
          <p>One cookie keeps you signed in. Behest has no adverts or trackers and does not sell data.</p>
        </Part>

        <Part title="Deleting your data">
          <p>
            Go to Account, then Your data. A founder deletes the whole business. Anyone else deletes their name,
            email, password and commands, while tasks stay with the business. Copies already in Notion, Slack or
            Google Calendar stay there.
          </p>
        </Part>
      </div>
    </main>
  );
}
