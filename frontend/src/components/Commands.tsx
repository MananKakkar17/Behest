import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useState } from "react";
import { api, type CommandResult, type Destinations, type Member, type Team } from "../lib/api";
import type { Me } from "../lib/api";
import { ActionCard } from "./ActionCard";
import { Button, Card, Field, Notice } from "./ui";

/** The command box and the cards waiting for a decision. */
export function Commands({ me }: { me: Me }) {
  const client = useQueryClient();
  const [words, setWords] = useState("");
  const founder = me.role === "founder";
  const pending = useQuery({
    queryKey: ["pending"],
    queryFn: async () => {
      const waiting = await api<CommandResult[]>("/commands/pending");
      const shown = client.getQueryData<CommandResult[]>(["pending"]) ?? [];
      // Cards decided during this visit stay on screen; anything new goes on top.
      const kept = shown.flatMap((old) => {
        const now = waiting.find((command) => command.id === old.id);
        if (now) return [now];
        return old.actions.every((action) => action.state !== "pending") ? [old] : [];
      });
      return [...waiting.filter((command) => !shown.some((old) => old.id === command.id)), ...kept];
    },
  });
  // An assistant may have added cards while you were in another window. No timer, so that a page left
  // open does not keep the session alive.
  const { refetch } = pending;
  useEffect(() => {
    const check = () => void refetch();
    window.addEventListener("focus", check);
    return () => window.removeEventListener("focus", check);
  }, [refetch]);
  const teams = useQuery({ queryKey: ["teams"], queryFn: () => api<Team[]>("/teams") });
  const members = useQuery({ queryKey: ["members"], queryFn: () => api<Member[]>("/members") });

  const destinations = useQuery({
    queryKey: ["destinations"],
    queryFn: () => api<Destinations>("/destinations"),
  });

  const send = useMutation({
    mutationFn: (text: string) => api<CommandResult>("/commands", "POST", { text }),
    onSuccess: (result) => {
      setWords("");
      client.setQueryData<CommandResult[]>(["pending"], (old = []) => [result, ...old]);
    },
  });

  function onDecided(result: CommandResult) {
    client.setQueryData<CommandResult[]>(["pending"], (old = []) =>
      old.map((command) => (command.id === result.id ? result : command)),
    );
    client.invalidateQueries({ queryKey: ["tasks"] });
    client.invalidateQueries({ queryKey: ["audit"] });
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (words.trim()) send.mutate(words);
  }

  // The server enforces these limits too; this only keeps the lists tidy.
  const myTeams = (teams.data ?? []).filter((team) => founder || team.id === me.team?.id);
  const people = (members.data ?? []).filter((member) => member.is_active !== false);

  return (
    <>
      <Card title="What needs doing?">
        <form onSubmit={submit} className="grid grid-cols-1 gap-2">
          <Field
            label="Command"
            value={words}
            maxLength={1000}
            autoComplete="off"
            hint="For example: Add the influencer review to marketing, high priority, due 10 January, and follow up next week."
            onChange={(e) => setWords(e.target.value)}
          />
          <Button type="submit" busy={send.isPending} className="justify-self-start">
            Make cards
          </Button>
          <Notice>{send.error?.message}</Notice>
        </form>
      </Card>

      <Notice>{pending.error?.message ?? teams.error?.message ?? members.error?.message}</Notice>
      {pending.data?.map((command) => (
        <Card key={command.id}>
          {command.source && <p className="text-sm text-quiet wrap-anywhere">Proposed by {command.source}</p>}
          <p className="mb-3 font-medium wrap-anywhere">{command.text}</p>
          {command.unclear.map((note) => (
            <p key={note} className="mb-3 text-accent-text wrap-anywhere">
              Not done: {note}
            </p>
          ))}
          {command.actions.length === 0 && <p className="text-quiet">No cards came out of that.</p>}
          <div className="grid grid-cols-1 gap-3">
            {command.actions.map((action, index) => (
              <ActionCard
                key={action.id}
                action={action}
                number={index + 1}
                parent={command.actions.find((a) => a.id === action.depends_on)}
                teams={myTeams}
                members={people}
                destinations={destinations.data}
                onDecided={onDecided}
              />
            ))}
          </div>
        </Card>
      ))}
    </>
  );
}
