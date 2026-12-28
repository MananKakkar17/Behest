"""Scores the real model on 30 labelled commands.

    cd backend
    uv run python -m evals.run

Needs GROQ_API_KEY in backend/.env. It sends the commands to Groq and prints every miss.
"""

import json
import sys
import time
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
    cards = []
    for item in extraction.actions:
        phrase = item.due_phrase if item.type == "create_task" else item.when_phrase
        due = dates.resolve(phrase, TODAY) if phrase else None
        card = {"type": item.type, "due": due.isoformat() if due else None}
        if item.type == "create_task":
            card |= {"team": item.team, "priority": item.priority or "medium", "assignee": item.assignee}
        cards.append(card)
    return cards


def main() -> None:
    model = GroqModel(Settings())
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]
    right, slowest = 0, 0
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
        if got == case["expected"]:
            right += 1
        else:
            print(f"MISS {number}: {case['command']}\n  expected {case['expected']}\n  got      {got}")
        slowest = max(slowest, reply.latency_ms if reply else 0)
        time.sleep(3)
    print(f"\n{right} of {len(cases)} commands gave exactly the right cards. Slowest reply: {slowest} ms.")


if __name__ == "__main__":
    main()
