"""Turning speech into text: what is accepted, who may use it, and that nothing is kept."""

import io
import logging
import math
import struct
import tempfile
import wave
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

from app.audio import MAX_BYTES
from app.llm import GroqModel, ModelError, NotConfigured
from tests.conftest import ORIGIN, browser, join, make_settings, signup
from tests.test_commands import count

KEY = "gsk_" + "a1B2c3D4e5F6g7H8i9J0" + "WXYZ"


def wav(seconds=2.0, rate=16000, channels=1, width=2, volume=8000) -> bytes:
    frames = int(seconds * rate)
    if width == 2:
        one = [int(volume * math.sin(i / 8)) for i in range(160)]
        samples = struct.pack("<160h", *one) * (frames * channels // 160 + 1)
    else:
        samples = bytes([200, 60]) * (frames * channels)
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setnchannels(channels)
        target.setsampwidth(width)
        target.setframerate(rate)
        target.writeframes(samples[: frames * channels * width])
    return out.getvalue()


def speak(client, audio=None, **headers):
    client.app.state.limiter.reset()
    headers = {"Content-Type": "audio/wav"} | headers
    return client.post("/api/transcriptions", content=audio or wav(), headers=headers)


def test_speech_comes_back_as_text_and_nothing_is_created(app, founder, owner):
    response = speak(founder)
    assert response.status_code == 200, response.text
    assert response.json() == {"text": "Add the influencer review to marketing"}
    [(sent, teams, key)] = app.state.model.recordings
    assert teams == ["Finance", "Marketing", "Sales"] and key is None
    assert count(owner, "commands") == 0 and count(owner, "voice_uses") == 1


def test_the_recording_and_the_words_are_kept_nowhere(app, founder, owner, caplog):
    app.state.model.words = "the secret launch is on friday"
    before = set(Path(tempfile.gettempdir()).iterdir())
    with caplog.at_level(logging.DEBUG):
        assert speak(founder).status_code == 200
    assert "secret launch" not in caplog.text
    assert not [p for p in set(Path(tempfile.gettempdir()).iterdir()) - before if p.suffix == ".wav"]
    with owner.connect() as c:
        columns = c.execute(text("SELECT * FROM voice_uses")).keys()
        rows = str(c.execute(text("SELECT * FROM voice_uses")).all())
    assert set(columns) == {"id", "workspace_id", "user_id", "seconds", "uses_server_key", "created_at"}
    assert "secret launch" not in rows


def test_only_the_samples_are_passed_on(app, founder):
    hidden = b"LIST" + struct.pack("<I", 12) + b"private-note"
    audio = wav() + hidden
    audio = audio[:4] + struct.pack("<I", len(audio) - 8) + audio[8:]
    assert speak(founder, audio).status_code == 200
    assert b"private-note" not in app.state.model.recordings[0][0]


@pytest.mark.parametrize(
    "audio",
    [
        b"not audio at all",
        b"\x1aE\xdf\xa3" + b"0" * 500,  # a webm file
        wav(channels=2),
        wav(rate=44100),
        wav(width=1),
        wav(seconds=62),
        wav(seconds=0.2),
        wav(volume=0),
        wav()[:2000],  # says two seconds, holds far less
    ],
    ids=["text", "webm", "stereo", "44kHz", "8-bit", "too long", "too short", "silence", "cut off"],
)
def test_a_bad_recording_is_refused_before_anything_is_spent(app, founder, owner, audio):
    response = speak(founder, audio)
    assert response.status_code == 422, response.text
    assert app.state.model.recordings == [] and count(owner, "voice_uses") == 0


def test_only_wav_is_taken(app, founder):
    assert speak(founder, **{"Content-Type": "audio/webm"}).status_code == 415
    assert speak(founder, **{"Content-Type": "application/json"}).status_code == 400
    assert app.state.model.recordings == []


def test_size_limits(founder):
    assert speak(founder, wav(seconds=60)).status_code == 200
    assert speak(founder, b"0" * (MAX_BYTES + 1)).status_code == 413
    # Only this address takes more than a small request.
    big = founder.post("/api/commands", content=b"0" * 70_000, headers={"Content-Type": "application/json"})
    assert big.status_code == 413


@pytest.mark.parametrize("role", ["member", "finance"])
def test_only_people_who_can_add_work_may_use_voice(app, founder, role):
    person, _ = join(founder, role, None if role == "finance" else "Marketing")
    assert speak(person).status_code == 403
    assert app.state.model.recordings == []


def test_a_recording_needs_a_session_the_csrf_token_and_our_origin(app, founder):
    assert speak(browser(app)).status_code == 401
    assert speak(founder, **{"X-CSRF-Token": "wrong"}).status_code == 403
    assert speak(founder, **{"Origin": "https://evil.example"}).status_code == 403
    assert founder.headers["Origin"] == ORIGIN and app.state.model.recordings == []


def test_a_team_lead_hints_only_their_own_team(app, founder):
    lead, _ = join(founder, "team_lead", "Sales")
    assert speak(lead).status_code == 200
    assert app.state.model.recordings[0][1] == ["Sales"]


def test_each_business_uses_its_own_key(app, founder, owner):
    founder.app.state.limiter.reset()
    assert founder.put("/api/connections/groq", json={"key": KEY}).status_code == 200
    assert speak(founder).status_code == 200
    other = browser(app)
    signup(other, workspace="Other")
    assert speak(other).status_code == 200
    assert [key for _, _, key in app.state.model.recordings] == [KEY, None]


def test_daily_limit_per_person(make_app):
    app = make_app(voice_per_user_per_day=2)
    founder = browser(app)
    signup(founder)
    assert [speak(founder).status_code for _ in range(3)] == [200, 200, 429]


def test_the_shared_key_has_one_limit_for_everyone(make_app):
    app = make_app(voice_in_total_per_day=1)
    first, second = browser(app), browser(app)
    signup(first, workspace="One")
    signup(second, workspace="Two")
    assert speak(first).status_code == 200
    assert speak(second).status_code == 429
    assert second.put("/api/connections/groq", json={"key": KEY}).status_code == 200
    assert speak(second).status_code == 200  # their own key is not shared


def test_too_many_at_once(app, founder):
    founder.app.state.limiter.reset()
    send = {"content": wav(), "headers": {"Content-Type": "audio/wav"}}
    codes = [founder.post("/api/transcriptions", **send).status_code for _ in range(7)]
    assert codes == [200] * 6 + [429]


@pytest.mark.parametrize(("error", "status"), [(ModelError("down"), 502), (NotConfigured("no key"), 503)])
def test_when_the_speech_service_fails(app, founder, error, status):
    app.state.model.error = error
    response = speak(founder)
    assert response.status_code == status and "down" not in response.text


def test_no_words_is_said_plainly(app, founder):
    app.state.model.words = "   "
    response = speak(founder)
    assert response.status_code == 422 and "did not hear any words" in response.text


# The real client, with the network replaced


def replies(monkeypatch, *answers):
    calls, queue = [], list(answers)

    def post(url, data=None, files=None, headers=None, timeout=None):
        calls.append({"url": url, "data": data, "files": files, "headers": headers, "timeout": timeout})
        answer = queue.pop(0)
        return httpx.Response(answer[0], json=answer[1], request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    return calls


def model(key="test-key"):
    return GroqModel(make_settings(groq_api_key=key))


def segment(words, no_speech=0.01, logprob=-0.2):
    return {"text": words, "no_speech_prob": no_speech, "avg_logprob": logprob}


def test_what_is_sent_to_groq(monkeypatch):
    calls = replies(monkeypatch, (200, {"text": "x", "segments": [segment(" Add a task.")]}))
    assert model().transcribe(b"RIFF", ["Marketing", "Sales"]) == " Add a task."
    [call] = calls
    assert call["url"].endswith("/audio/transcriptions")
    assert call["data"]["model"] == "whisper-large-v3-turbo"
    assert call["data"]["prompt"] == "Teams: Marketing, Sales."
    assert call["files"]["file"] == ("command.wav", b"RIFF", "audio/wav")
    assert call["headers"]["Authorization"] == "Bearer test-key" and call["timeout"] == 30


def test_parts_that_are_probably_not_speech_are_dropped(monkeypatch):
    parts = [segment(" Call Ravi."), segment(" Thank you for watching.", no_speech=0.9, logprob=-1.4)]
    replies(monkeypatch, (200, {"text": "both", "segments": parts}))
    assert model().transcribe(b"RIFF", ["Sales"]) == " Call Ravi."


def test_the_second_model_is_tried_when_the_first_fails(monkeypatch):
    calls = replies(monkeypatch, (429, {}), (200, {"text": "hello"}))
    assert model().transcribe(b"RIFF", ["Sales"]) == "hello"
    assert [c["data"]["model"] for c in calls] == ["whisper-large-v3-turbo", "whisper-large-v3"]


def test_both_failing_or_no_key(monkeypatch):
    calls = replies(monkeypatch, (500, {}), (200, {"segments": "nonsense"}))
    with pytest.raises(ModelError):
        model().transcribe(b"RIFF", ["Sales"])
    with pytest.raises(NotConfigured):
        model(key="").transcribe(b"RIFF", ["Sales"])
    assert len(calls) == 2
