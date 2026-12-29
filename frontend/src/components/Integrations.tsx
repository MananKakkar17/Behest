import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, ApiError, type Integrations as State, type Place, type Provider, type Team } from "../lib/api";
import { Button, Card, Field, Notice, Select } from "./ui";

const STEPS = {
  notion: [
    "Open notion.so/my-integrations and create an internal integration.",
    "Allow it to read, insert and update content, then copy its token.",
    "In Notion, open each team's task database, then add the integration under Connections.",
  ],
  slack: [
    "Open api.slack.com/apps and create an app from scratch.",
    "Under OAuth & Permissions, add the bot scopes chat:write, chat:write.public and channels:read.",
    "Install it to your workspace and copy the Bot User OAuth Token.",
  ],
  google: [
    "In Google Cloud Console, create a project and enable the Google Calendar API.",
    "Set up the consent screen and add yourself as a test user.",
    "Create an OAuth client of type Web application, with the redirect address shown below.",
  ],
};

function useChange(invalidate = true) {
  const client = useQueryClient();
  return (result: State) => {
    client.setQueryData(["integrations"], result);
    if (!invalidate) return;
    client.invalidateQueries({ queryKey: ["destinations"] });
    client.invalidateQueries({ queryKey: ["audit"] });
  };
}

/** The other tools a business copies its work to. */
export function Integrations() {
  const state = useQuery({ queryKey: ["integrations"], queryFn: () => api<State>("/integrations") });
  const teams = useQuery({ queryKey: ["teams"], queryFn: () => api<Team[]>("/teams") });
  const [params] = useSearchParams();
  const google = params.get("google");
  const data = state.data;

  return (
    <>
      <Notice>{state.error?.message ?? teams.error?.message}</Notice>
      {google === "failed" && <Notice>Google Calendar was not connected. Try signing in again.</Notice>}
      {data && !data.ready && <Notice>This server cannot store keys yet: SECRETS_KEY is not set.</Notice>}
      {data?.ready && (
        <>
          <ByTeam name="Notion" kind="notion" place="database" provider={data.notion} teams={teams.data ?? []}>
            Each approved task becomes a page in its team's database. Later changes update the page.
          </ByTeam>
          <ByTeam name="Slack" kind="slack" place="channel" provider={data.slack} teams={teams.data ?? []}>
            Each approved task is announced in its team's channel.
          </ByTeam>
          <Google provider={data.google} redirect={data.redirect_uri} />
        </>
      )}
    </>
  );
}

function HowTo({ kind, children }: { kind: keyof typeof STEPS; children?: ReactNode }) {
  return (
    <details className="mb-3">
      <summary className="cursor-pointer py-1 text-accent-text underline underline-offset-4">How to get this</summary>
      <ol className="mt-2 list-decimal space-y-1 pl-5">
        {STEPS[kind].map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
      {children}
    </details>
  );
}

function Actions({ kind, name }: { kind: string; name: string }) {
  const changed = useChange();
  const test = useMutation({ mutationFn: () => api<{ message: string }>(`/integrations/${kind}/test`, "POST") });
  const remove = useMutation({ mutationFn: () => api<State>(`/integrations/${kind}`, "DELETE"), onSuccess: changed });
  return (
    <div className="grid grid-cols-1 gap-2">
      <Notice>{test.error?.message ?? remove.error?.message}</Notice>
      <p role="status" className="font-medium">
        {test.data?.message}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button type="button" tone="secondary" busy={test.isPending} onClick={() => test.mutate()}>
          Test {name}
        </Button>
        <Button type="button" tone="secondary" busy={remove.isPending} onClick={() => remove.mutate()}>
          Disconnect {name}
        </Button>
      </div>
    </div>
  );
}

function ByTeam({
  name,
  kind,
  place,
  provider,
  teams,
  children,
}: {
  name: string;
  kind: "notion" | "slack";
  place: string;
  provider: Provider | null;
  teams: Team[];
  children: ReactNode;
}) {
  const changed = useChange();
  const [token, setToken] = useState("");
  const places = useQuery({
    queryKey: ["places", kind, provider?.hint],
    queryFn: () => api<Place[]>(`/integrations/${kind}/places`),
    enabled: !!provider,
    refetchOnWindowFocus: false,
  });
  const connect = useMutation({
    mutationFn: () => api<State>(`/integrations/${kind}`, "PUT", { token }),
    onSuccess: (result) => {
      setToken("");
      changed(result);
    },
  });
  const choose = useMutation({
    mutationFn: ({ team, id }: { team: string; id: string | null }) =>
      api<State>(`/integrations/${kind}/teams/${team}`, "PUT", { place_id: id }),
    onSuccess: changed,
  });
  const error = connect.error as ApiError | null;

  function submit(event: FormEvent) {
    event.preventDefault();
    connect.mutate();
  }

  return (
    <Card title={name}>
      <p className="mb-3 max-w-prose">{children}</p>
      {!provider && (
        <>
          <HowTo kind={kind} />
          <form onSubmit={submit} noValidate className="grid max-w-sm grid-cols-1 gap-3">
            <Notice>{error && !error.fields.token ? error.message : null}</Notice>
            <Field
              label={`${name} token`}
              type="password"
              autoComplete="off"
              value={token}
              maxLength={250}
              error={error?.fields.token}
              hint="Stored encrypted and never shown again."
              onChange={(e) => setToken(e.target.value)}
            />
            <Button type="submit" busy={connect.isPending} className="justify-self-start">
              Connect {name}
            </Button>
          </form>
        </>
      )}
      {provider && (
        <div className="grid grid-cols-1 gap-3">
          <p className="font-medium wrap-anywhere">
            Connected to {provider.account}, token ending {provider.hint}.
          </p>
          <Notice>{places.error?.message ?? choose.error?.message}</Notice>
          {places.data?.length === 0 && (
            <p className="text-quiet">
              No {place} is visible yet. Share one with the integration, then reload this page.
            </p>
          )}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {teams.map((team) => (
              <Select
                key={team.id}
                label={`${team.name} ${place}`}
                value={provider.teams[team.id]?.id ?? ""}
                disabled={choose.isPending || !places.data}
                onChange={(e) => choose.mutate({ team: team.id, id: e.target.value || null })}
              >
                <option value="">Do not send</option>
                {(places.data ?? Object.values(provider.teams)).map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.name}
                  </option>
                ))}
              </Select>
            ))}
          </div>
          {kind === "notion" && (
            <p className="text-sm text-quiet">
              Choosing a database adds any missing columns: App Task ID, Priority, Due and Progress.
            </p>
          )}
          <Actions kind={kind} name={name} />
        </div>
      )}
    </Card>
  );
}

function Google({ provider, redirect }: { provider: Provider | null; redirect: string }) {
  const changed = useChange();
  const [id, setId] = useState("");
  const [secret, setSecret] = useState("");
  const save = useMutation({
    mutationFn: () => api<State>("/integrations/google", "PUT", { client_id: id, client_secret: secret }),
    onSuccess: (result) => {
      setId("");
      setSecret("");
      changed(result);
    },
  });
  const signIn = useMutation({
    mutationFn: () => api<{ url: string }>("/integrations/google/connect", "POST"),
    onSuccess: ({ url }) => window.location.assign(url),
  });
  const error = save.error as ApiError | null;

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <Card title="Google Calendar">
      <p className="mb-3 max-w-prose">Each approved follow-up becomes an all-day event on your calendar.</p>
      {!provider && (
        <>
          <HowTo kind="google">
            <p className="mt-2 wrap-anywhere">
              Redirect address: <code className="font-mono">{redirect}</code>
            </p>
          </HowTo>
          <form onSubmit={submit} noValidate className="grid max-w-sm grid-cols-1 gap-3">
            <Notice>{error && !Object.keys(error.fields).length ? error.message : null}</Notice>
            <Field label="Client ID" autoComplete="off" value={id} maxLength={200} error={error?.fields.client_id} onChange={(e) => setId(e.target.value)} />
            <Field label="Client secret" type="password" autoComplete="off" value={secret} maxLength={200} error={error?.fields.client_secret} onChange={(e) => setSecret(e.target.value)} />
            <Button type="submit" busy={save.isPending} className="justify-self-start">
              Save client
            </Button>
          </form>
        </>
      )}
      {provider && !provider.connected && (
        <div className="grid grid-cols-1 gap-3">
          <p className="font-medium">Saved. Now sign in with the Google account whose calendar to use.</p>
          <Notice>{signIn.error?.message}</Notice>
          <Button busy={signIn.isPending} className="justify-self-start" onClick={() => signIn.mutate()}>
            Sign in with Google
          </Button>
          <Actions kind="google" name="Google" />
        </div>
      )}
      {provider?.connected && (
        <div className="grid grid-cols-1 gap-3">
          <p className="font-medium">Connected. Follow-ups go to your primary calendar.</p>
          <p className="text-sm text-quiet">
            While your Google app is in testing, this sign-in expires after 7 days.
          </p>
          <Button tone="quiet" className="justify-self-start" onClick={() => signIn.mutate()}>
            Sign in again
          </Button>
          <Actions kind="google" name="Google" />
        </div>
      )}
    </Card>
  );
}
