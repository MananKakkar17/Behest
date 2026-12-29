import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { Integrations } from "../components/Integrations";
import { Button, Card, Field, Notice, PageTitle } from "../components/ui";
import { type AgentToken, api, ApiError, type Connections as State, type Me } from "../lib/api";

export function Connections({ me }: { me: Me }) {
  const founder = me.permissions.includes("manage_connections");
  return (
    <>
      <PageTitle title="Connections">
        {founder ? "Your own key, your other tools and your own assistant." : "Connect your own assistant."}
      </PageTitle>
      <div className="grid grid-cols-1 gap-4">
        {founder && <Integrations />}
        {founder && <GroqKey />}
        <Assistants founder={founder} />
      </div>
    </>
  );
}

function GroqKey() {
  const client = useQueryClient();
  const [key, setKey] = useState("");
  const state = useQuery({ queryKey: ["connections"], queryFn: () => api<State>("/connections") });
  const done = (result: State) => {
    client.setQueryData(["connections"], result);
    client.invalidateQueries({ queryKey: ["audit"] });
  };
  const save = useMutation({
    mutationFn: () => api<State>("/connections/groq", "PUT", { key }),
    onSuccess: (result) => {
      setKey("");
      done(result);
    },
  });
  const remove = useMutation({ mutationFn: () => api<State>("/connections/groq", "DELETE"), onSuccess: done });
  const error = save.error as ApiError | null;
  const data = state.data;

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <Card title="Groq key">
      <p className="mb-3 max-w-prose">
        Behest reads typed commands with Groq. With your own key, your business gets its own daily limit.
      </p>
      <Notice>{state.error?.message ?? remove.error?.message}</Notice>
      {data && (
        <p className="mb-3 font-medium">
          {data.groq
            ? `Your key ending ${data.groq.last4} is in use.`
            : data.builtin_ready
              ? "You are using the built-in key."
              : "No key is set up yet, so typed commands will not work."}
        </p>
      )}
      {data && !data.own_keys_ready && <Notice>This server cannot store keys yet: SECRETS_KEY is not set.</Notice>}
      {data?.own_keys_ready && (
        <form onSubmit={submit} noValidate className="grid max-w-sm grid-cols-1 gap-3">
          <Notice>{error && !error.fields.key ? error.message : null}</Notice>
          <Field
            label="Your Groq key"
            type="password"
            autoComplete="off"
            value={key}
            maxLength={200}
            error={error?.fields.key}
            hint="Stored encrypted and never shown again."
            onChange={(e) => setKey(e.target.value)}
          />
          <div className="flex flex-wrap gap-2">
            <Button type="submit" busy={save.isPending}>
              Check and save
            </Button>
            {data.groq && (
              <Button type="button" tone="secondary" busy={remove.isPending} onClick={() => remove.mutate()}>
                Remove key
              </Button>
            )}
          </div>
        </form>
      )}
    </Card>
  );
}

function Assistants({ founder }: { founder: boolean }) {
  const client = useQueryClient();
  const [name, setName] = useState("");
  const [token, setToken] = useState("");
  const [copied, setCopied] = useState(false);
  const tokens = useQuery({ queryKey: ["agent-tokens"], queryFn: () => api<AgentToken[]>("/agent-tokens") });
  const refresh = () => {
    client.invalidateQueries({ queryKey: ["audit"] });
    return client.invalidateQueries({ queryKey: ["agent-tokens"] });
  };
  const create = useMutation({
    mutationFn: () => api<AgentToken & { token: string }>("/agent-tokens", "POST", { name }),
    onSuccess: (made) => {
      setName("");
      setToken(made.token);
      setCopied(false);
      return refresh();
    },
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api(`/agent-tokens/${id}`, "DELETE"),
    onSuccess: () => {
      setToken("");
      return refresh();
    },
  });
  const error = create.error as ApiError | null;
  const address = `${window.location.origin}/api/mcp`;
  const command = `claude mcp add --transport http behest ${address} --header "Authorization: Bearer ${token}"`;

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate();
  }

  return (
    <Card title="Your own assistant">
      <p className="mb-3 max-w-prose">
        Connect an assistant that supports MCP, such as Claude Code. It can read your tasks and propose new ones. You
        still approve every card here.
      </p>
      <p className="mb-3 wrap-anywhere">
        Address: <code className="font-mono">{address}</code>
      </p>
      <form onSubmit={submit} noValidate className="grid max-w-sm grid-cols-1 gap-3">
        <Notice>{error && !error.fields.name ? error.message : null}</Notice>
        <Field
          label="Name for this assistant"
          value={name}
          maxLength={40}
          autoComplete="off"
          error={error?.fields.name}
          hint="For example: Claude on my laptop."
          onChange={(e) => setName(e.target.value)}
        />
        <Button type="submit" busy={create.isPending} className="justify-self-start">
          Create token
        </Button>
      </form>

      {token && (
        <div className="mt-4 grid grid-cols-1 gap-2 rounded-lg border border-field-line p-3">
          <p className="font-medium">Copy this now. It is not shown again, and it lasts 90 days.</p>
          <code className="font-mono text-sm break-all" data-testid="agent-token">
            {token}
          </code>
          <p>For Claude Code, run:</p>
          <code className="font-mono text-sm break-all">{command}</code>
          <Button
            tone="secondary"
            className="justify-self-start"
            onClick={() => navigator.clipboard.writeText(command).then(() => setCopied(true))}
          >
            {copied ? "Copied" : "Copy command"}
          </Button>
        </div>
      )}

      <Notice>{tokens.error?.message ?? revoke.error?.message}</Notice>
      {!!tokens.data?.length && (
        <>
          <h3 className="mt-6 mb-2 font-semibold">Connected</h3>
          <ul className="divide-y divide-line">
            {tokens.data.map((item) => (
              <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span className="min-w-0 wrap-anywhere">
                  {item.name}
                  <span className="block text-sm text-quiet">
                    {[
                      `Ends in ${item.last4}`,
                      founder && item.owner,
                      item.last_used_at ? `Last used ${new Date(item.last_used_at).toLocaleDateString()}` : "Never used",
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                </span>
                <Button tone="quiet" aria-label={`Remove ${item.name}`} onClick={() => revoke.mutate(item.id)}>
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        </>
      )}
    </Card>
  );
}
