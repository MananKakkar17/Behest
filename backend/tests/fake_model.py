"""Stands in for the language model, so tests are exact and cost nothing."""

from app.llm import Extraction, Reply


def task(title="Influencer review", team="Marketing", **more) -> dict:
    return {"type": "create_task", "title": title, "team": team, **more}


def followup(refers_to=0, when_phrase="next week") -> dict:
    return {"type": "create_followup", "refers_to": refers_to, "when_phrase": when_phrase}


class FakeModel:
    def __init__(self) -> None:
        self.actions: list[dict] = [task()]
        self.unclear: list[str] = []
        self.error: Exception | None = None
        self.seen: list[tuple[str, list[str]]] = []

    def extract(self, text: str, teams: list[str]) -> Reply:
        self.seen.append((text, teams))
        if self.error:
            raise self.error
        extraction = Extraction.model_validate({"actions": self.actions, "unclear": self.unclear})
        return Reply(extraction, "fake", 10, 1)
