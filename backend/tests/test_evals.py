"""The labelled commands must stay readable and agree with the date code."""

import json

from app import dates
from app.llm import Extraction
from evals.run import CASES, TODAY, summarise


def test_labels_are_well_formed():
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]
    assert len(cases) == 30
    for case in cases:
        for card in case["expected"]:
            assert card["type"] in ("create_task", "create_followup")


def test_scoring_reads_a_reply_the_way_the_app_does():
    extraction = Extraction.model_validate(
        {
            "actions": [{"type": "create_task", "team": "Sales", "due_phrase": "next friday"}],
            "unclear": [],
        }
    )
    assert summarise(extraction) == [
        {
            "type": "create_task",
            "due": dates.resolve("next friday", TODAY).isoformat(),
            "team": "Sales",
            "priority": "medium",
            "assignee": None,
        }
    ]
