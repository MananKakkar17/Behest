"""Scores the real model on labelled commands.

    cd backend
    uv run python -m evals.run                     the 70 commands used while building
    uv run python -m evals.run --held-out          the 30 that nothing was tuned on
    uv run python -m evals.run --backup            the smaller model the app falls back to
    uv run python -m evals.run --only 31 32 45     just those lines of the file
    uv run python -m evals.run --held-out --audio recordings --report evals/voice.md

With --audio, each command is taken from a recording of someone reading it: recordings/1.m4a is the
first line of the file, 2.m4a the second, and so on (.wav and .mp3 also work).

Needs GROQ_API_KEY in backend/.env. It sends the commands to Groq and prints every miss.
"""

import argparse
import json
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from app import dates
from app.config import Settings
from app.llm import Extraction, GroqModel, ModelError, NotConfigured
from app.pipeline import _list_filters, _words

TODAY = date(2026, 12, 28)  # the labels assume this day, so that "tomorrow" always has one right answer
TEAMS = ["Finance", "Marketing", "Sales"]
CASES = Path(__file__).with_name("commands.jsonl")
HELD_OUT = Path(__file__).with_name("heldout.jsonl")


def summarise(extraction: Extraction) -> list[dict]:
    """What the cards would show, without needing a database. Uses the app's own date and list code."""
    teams = [SimpleNamespace(id=name, name=name) for name in TEAMS]
    cards, task_dates = [], {}
    for position, item in enumerate(extraction.actions):
        due = dates.resolve(item.due_phrase, TODAY) if item.due_phrase else None
        if item.type == "create_followup":
            of = item.refers_to if item.refers_to is not None else position - 1
            phrase = item.when_phrase
            due = dates.resolve_follow_up(phrase, TODAY, task_dates.get(of)) if phrase else None
        card = {"type": item.type, "due": due.isoformat() if due else None}
        if item.type == "create_task":
            task_dates[position] = due
            card |= {"team": item.team, "priority": item.priority or "medium", "assignee": item.assignee}
        elif item.type == "update_task":
            card |= {"task": item.task, "status": item.status, "priority": item.priority}
        elif item.type == "show_list":
            asks, _ = _list_filters(item, teams, TODAY)
            card |= {"team": asks["team_id"], "status": asks["status"]}
            card["due"] = "overdue" if asks["overdue"] else asks["until"]
        elif item.type == "undo":
            card = {"type": "undo", "task": item.task}
        cards.append(card)
    return cards


def _same(got: dict, expected: dict) -> bool:
    """Words naming a task count as the same if the app would look for the same words."""
    if got.keys() != expected.keys():
        return False
    for key, value in expected.items():
        if key == "task" and value is not None:
            if _words(got[key] or "") != _words(value):
                return False
        elif got[key] != value:
            return False
    return True


def asked(extraction: Extraction, cards: list[dict]) -> bool:
    """Did the person get told something needs their attention?"""
    for item, card in zip(extraction.actions, cards, strict=True):
        if item.type == "create_task" and (card["team"] is None or (item.due_phrase and not card["due"])):
            return True
    return bool(extraction.unclear)


def should_ask(case: dict) -> bool:
    """A request the app cannot do, or a task with something missing that only the person can supply."""
    no_team = any(c["type"] == "create_task" and c["team"] is None for c in case["expected"])
    return case.get("ask", False) or not case["expected"] or no_team


def score(case: dict, extraction: Extraction | None) -> dict[str, list[bool]]:
    """One case, measured several ways. Each list holds one entry per thing that could be right."""
    expected = case["expected"]
    cards = summarise(extraction) if extraction else []
    told = asked(extraction, cards) if extraction else False
    aligned = cards if len(cards) == len(expected) else [None] * len(expected)
    pairs = list(zip(aligned, expected, strict=True))
    right = extraction is not None and len(cards) == len(expected)
    right = right and all(_same(got, want) for got, want in pairs) and told == should_ask(case)
    return {
        "whole": [right],
        "team": [bool(g) and g.get("team") == w["team"] for g, w in pairs if w.get("team")],
        "due": [bool(g) and g.get("due") == w["due"] for g, w in pairs if w.get("due")],
        "asks": [told] if should_ask(case) else [],
    }


MEASURES = [
    ("whole", "Whole command right", 85),
    ("team", "Correct team", 95),
    ("due", "Correct due date", 95),
    ("asks", "Asks when it should", 90),
]


def table(totals: dict[str, list[bool]], latencies: list[int]) -> str:
    rows = ["| Measure | Result | Target |", "|---|---|---|"]
    for key, name, target in MEASURES:
        got = totals.get(key, [])
        if got:
            rows.append(
                f"| {name} | {sum(got)} of {len(got)} ({100 * sum(got) / len(got):.0f}%) | {target}% |"
            )
    if latencies:
        slow = sorted(latencies)[max(0, round(0.95 * len(latencies)) - 1)]
        rows.append(f"| Model reply time, 95th percentile | {slow / 1000:.1f} s | under 5 s |")
    return "\n".join(rows)


def _recording(folder: Path, number: int) -> Path | None:
    found = (folder / f"{number}{suffix}" for suffix in (".wav", ".m4a", ".mp3"))
    return next((path for path in found if path.is_file()), None)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--held-out", action="store_true")
    parser.add_argument("--audio", type=Path, help="a folder of recordings, named by line number")
    parser.add_argument("--backup", action="store_true", help="ask only the fallback model")
    parser.add_argument("--only", type=int, nargs="+", help="line numbers to run")
    parser.add_argument("--report", type=Path, help="also write the results to this file")
    args = parser.parse_args()

    settings = Settings()
    if args.backup:
        settings.groq_model = settings.groq_fallback_model
    model = GroqModel(settings)
    source = HELD_OUT if args.held_out else CASES
    cases = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines()]
    totals: dict[str, list[bool]] = {}
    latencies, misses, answered = [], [], Counter()
    for number, case in enumerate(cases, 1):
        words = case["command"]
        if args.only and number not in args.only:
            continue
        if args.audio:
            path = _recording(args.audio, number)
            if path is None:
                continue
        for attempt in range(2):
            try:
                if args.audio:
                    words = model.transcribe(path.read_bytes(), TEAMS, filename=path.name).strip()
                reply = model.extract(words, TEAMS)
                break
            except NotConfigured:
                sys.exit("Put GROQ_API_KEY in backend/.env first.")
            except ModelError:
                reply = None
                if not attempt:
                    time.sleep(30)  # most likely the free tier's per-minute limit
        answered[reply.model if reply else "no reply"] += 1
        if reply:
            latencies.append(reply.latency_ms)
        result = score(case, reply.extraction if reply else None)
        for key, values in result.items():
            totals.setdefault(key, []).extend(values)
        if not result["whole"][0]:
            got = (summarise(reply.extraction), reply.extraction.unclear) if reply else None
            misses.append(f"{number}. {words}\n  expected {case['expected']}\n  got      {got}")
            print("MISS", misses[-1], flush=True)
        time.sleep(8)  # about 900 tokens each, and the free tier allows 8,000 a minute

    if not latencies:
        sys.exit("Nothing was answered.")
    result = table(totals, latencies)
    print(f"\n{result}\n\nAnswered by: {dict(answered)}")
    if args.report:
        heard = " from recordings" if args.audio else ""
        kind = "held-out" if args.held_out else "tuning"
        args.report.write_text(
            f"# Accuracy{heard}: {sum(answered.values())} {kind} commands, {date.today()}\n\n{result}\n\n"
            f"Answered by: {dict(answered)}\n\n## Misses\n\n"
            + ("\n\n".join(f"```\n{miss}\n```" for miss in misses) or "None.")
            + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
