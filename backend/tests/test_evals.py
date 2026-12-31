"""The labelled commands must stay readable and agree with the date code."""

import json

from app import dates
from app.llm import Extraction
from evals.run import CASES, HELD_OUT, TODAY, score, summarise


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_labels_are_well_formed():
    built_with, held_out = read(CASES), read(HELD_OUT)
    assert (len(built_with), len(held_out)) == (70, 30)
    # A command in both sets would make the held-out score worthless.
    assert not {c["command"].lower() for c in built_with} & {c["command"].lower() for c in held_out}
    types = {"create_task", "create_followup", "update_task", "show_list", "undo"}
    for case in built_with + held_out:
        assert {card["type"] for card in case["expected"]} <= types
    assert {card["type"] for case in held_out for card in case["expected"]} == types


def test_a_perfect_reply_scores_full_marks_and_a_silent_one_does_not():
    case = {"command": "x", "expected": []}
    refused = Extraction.model_validate({"actions": [], "unclear": ["Cannot delete"]})
    silent = Extraction.model_validate({"actions": [], "unclear": []})
    assert score(case, refused)["whole"] == [True] and score(case, refused)["asks"] == [True]
    assert score(case, silent)["whole"] == [False] and score(case, None)["whole"] == [False]


def test_the_words_naming_a_task_are_compared_as_the_app_would():
    want = {"type": "update_task", "task": "demo deck", "status": "done", "priority": None, "due": None}
    reply = {
        "actions": [{"type": "update_task", "task": "the demo deck task", "status": "done"}],
        "unclear": [],
    }
    assert score({"expected": [want]}, Extraction.model_validate(reply))["whole"] == [True]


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
