"""Checks a recording before any of it is sent on.

The browser sends 16 kHz mono 16-bit WAV. That is what the speech model works at anyway, and it lets
the server measure the real length without any audio library. What goes on is a new file built from
the samples alone, so nothing else in the upload travels with them.
"""

import io
import sys
import wave
from array import array

RATE = 16_000
MIN_SECONDS = 0.5
MAX_SECONDS = 60
MAX_BYTES = 2_000_000  # a full minute is about 1.92 MB
QUIET = 300  # out of 32767: below this peak nobody spoke


class BadAudio(ValueError):
    """The message is written for the person using the app."""


def clean_wav(data: bytes) -> tuple[bytes, float]:
    """Returns the recording as a plain WAV file, and its length in seconds."""
    try:
        with wave.open(io.BytesIO(data)) as source:
            shape = (source.getnchannels(), source.getsampwidth(), source.getframerate())
            frames = source.getnframes()
            samples = source.readframes(min(frames, (MAX_SECONDS + 1) * RATE))
    except wave.Error, EOFError:
        raise BadAudio("That is not a recording Behest can read.") from None
    if shape != (1, 2, RATE):
        raise BadAudio("That is not a recording Behest can read.")
    seconds = frames / RATE
    if seconds > MAX_SECONDS + 0.5:
        raise BadAudio(f"Keep it under {MAX_SECONDS} seconds.")
    if seconds < MIN_SECONDS:
        raise BadAudio("That was too short. Hold on a little longer.")
    if len(samples) != frames * 2:
        raise BadAudio("The recording arrived incomplete. Try again.")

    values = array("h")
    values.frombytes(samples)
    if sys.byteorder == "big":
        values.byteswap()
    if max(map(abs, values)) < QUIET:
        raise BadAudio("I did not hear anything. Check your microphone.")

    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(RATE)
        target.writeframes(samples)
    return out.getvalue(), seconds
