"""Scores the real model on 30 labelled commands.

    cd backend
    uv run python -m evals.run

Needs GROQ_API_KEY in backend/.env. It sends the commands to Groq and prints every miss.
"""

import json
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

from app import dates
from app.config import Settings
from app.llm import Extraction, GroqModel, ModelError, NotConfigured

TODAY = date(2026, 12, 28)  # the labels in commands.jsonl assume this day
TEAMS = ["Finance", "Marketing", "Sales"]
CASES = Path(__file__).with_name("commands.jsonl")


def summarise(extraction: Extraction) -> list[dict]:
    """What the cards would show, without needing a database."""
    cards, task_dates = [], {}
    for position, item in enumerate(extraction.actions):
        if item.type == "create_task":
            due = dates.resolve(item.due_phrase, TODAY) if item.due_phrase else None
            task_dates[position] = due
        else:
            of = item.refers_to if item.refers_to is not None else position - 1
            phrase = item.when_phrase
            due = dates.resolve_follow_up(phrase, TODAY, task_dates.get(of)) if phrase else None
        card = {"type": item.type, "due": due.isoformat() if due else None}
        if item.type == "create_task":
            card |= {"team": item.team, "priority": item.priority or "medium", "assignee": item.assignee}
        cards.append(card)
    return cards


def main() -> None:
    model = GroqModel(Settings())
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]
    right, slowest = 0, 0
    answered = Counter()
    for number, case in enumerate(cases, 1):
        for attempt in range(2):
            try:
                reply = model.extract(case["command"], TEAMS)
                break
            except NotConfigured:
                sys.exit("Put GROQ_API_KEY in backend/.env first.")
            except ModelError:
                if attempt:
                    reply = None
                else:
                    time.sleep(30)  # most likely the free tier's per-minute limit
        got = summarise(reply.extraction) if reply else None
        answered[reply.model if reply else "no reply"] += 1
        if got == case["expected"]:
            right += 1
        else:
            print(f"MISS {number}: {case['command']}\n  expected {case['expected']}\n  got      {got}")
        slowest = max(slowest, reply.latency_ms if reply else 0)
        time.sleep(7)  # about 750 tokens each, and the free tier allows 8,000 a minute
    print(f"\n{right} of {len(cases)} commands gave exactly the right cards. Slowest reply: {slowest} ms.")
    print("Answered by:", dict(answered))


if __name__ == "__main__":
    main()
