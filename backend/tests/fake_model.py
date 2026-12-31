"""Stands in for the language model, so tests are exact and cost nothing."""

from app.llm import Extraction, Reply


def task(title="Influencer review", team="Marketing", **more) -> dict:
    return {"type": "create_task", "title": title, "team": team, **more}


def followup(refers_to=0, when_phrase="next week") -> dict:
    return {"type": "create_followup", "refers_to": refers_to, "when_phrase": when_phrase}


def change(task="influencer review", **more) -> dict:
    return {"type": "update_task", "task": task, **more}


def show(**more) -> dict:
    return {"type": "show_list", **more}


def undo(task=None) -> dict:
    return {"type": "undo", "task": task}


class FakeModel:
    def __init__(self) -> None:
        self.actions: list[dict] = [task()]
        self.unclear: list[str] = []
        self.error: Exception | None = None
        self.seen: list[tuple[str, list[str]]] = []
        self.keys: list[str | None] = []  # which key each call was made with
        self.key_accepted = True
        self.words = "Add the influencer review to marketing"
        self.recordings: list[tuple[bytes, list[str], str | None]] = []

    def check_key(self, key: str) -> bool:
        if self.error:
            raise self.error
        return self.key_accepted

    def transcribe(self, wav: bytes, teams: list[str], api_key: str | None = None) -> str:
        self.recordings.append((wav, teams, api_key))
        if self.error:
            raise self.error
        return self.words

    def extract(self, text: str, teams: list[str], api_key: str | None = None) -> Reply:
        self.seen.append((text, teams))
        self.keys.append(api_key)
        if self.error:
            raise self.error
        extraction = Extraction.model_validate({"actions": self.actions, "unclear": self.unclear})
        return Reply(extraction, "fake", 10, 1)
