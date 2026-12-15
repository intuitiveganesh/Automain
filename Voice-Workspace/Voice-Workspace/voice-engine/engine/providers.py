"""Provider interfaces and their fakes. Fakes never touch a network, a phone or a vendor account; the real
adapters are in real.py."""
from typing import Protocol


class Telephony(Protocol):
    def place_call(self, call_id: str, to: str, answer_url: str, hangup_url: str, time_limit: int) -> str:
        """Dial `to`; returns the provider's id. Answer and hang-up arrive later through the engine."""

    def hang_up(self, provider_id: str, ringing: bool = False) -> None:
        """End a call; `ringing` when it may not have been answered yet."""

    def verify(self, url: str, headers, params: dict) -> str | None:
        """The request's nonce if a webhook POST to `url` with form `params` carries the provider's valid
        signature, else None. The caller rejects a nonce it has seen before."""

    def dial_staff(self, call_id: str, to: str, room: str, ring_timeout: int) -> str:
        """Ring a staff number for a warm transfer; once answered, that leg is in media room `room`. Blocks until
        it is answered or not: 'answered', or why not: 'busy', 'no-answer', 'declined' or 'failed'."""

    def transfer(self, call_id: str, room: str, to_room: str) -> None:
        """The bridge: move the answered staff leg from `room` into the caller's room `to_room`."""

    def drop_staff(self, call_id: str, room: str) -> None:
        """End the staff leg wherever it is, if there is one. Safe to call when there is none."""


class Channel(Protocol):
    def listen(self, timeout: float) -> bytes | None:
        """One caller turn as WAV audio, or None after `timeout` of silence or when the caller has gone."""

    def play(self, audio: bytes) -> None: ...

    def left(self) -> bool:
        """True once someone else in the room has left it (after a warm transfer: staff or caller)."""

    def close(self) -> None: ...


class Media(Protocol):
    def create_room(self, room: str) -> None: ...

    def sip_uri(self, room: str) -> str:
        """Where the telephony provider sends the answered call so it joins `room`."""

    def connect(self, room: str) -> Channel: ...


class Speech(Protocol):
    """An adapter with language identification also has `detect_language(audio) -> (text, language)`: the turn's
    text and its name in config.LANGUAGES, or None. Optional: without it the engine checks the text (language.py)."""

    def transcribe(self, audio: bytes, language: str) -> str: ...

    def speak(self, text: str, language: str) -> bytes: ...


class Brain(Protocol):
    def chat(self, system: str, turns: list[dict]) -> str:
        """The model's reply. `turns` alternate {"role": "user" or "assistant", "text": ...}, starting with user."""


class FakeTelephony:
    """Answers every call unless `results` gives another Plivo CallStatus (busy, no-answer, failed, cancel) for
    the number, and every staff number unless `results` gives a dial_staff result. Never dials. Takes no webhooks:
    it tells the engine directly. A bridged call ends at once, as if caller and staff spoke and hung up."""

    def __init__(self, results=None):
        self.results, self.placed, self.hung, self.engine = results or {}, [], [], None
        self.staff, self.bridged, self.dropped = [], [], []

    def place_call(self, call_id, to, answer_url, hangup_url, time_limit):
        self.placed.append(call_id)
        status = self.results.get(to, "answered")
        if status == "answered":
            self.engine.spawn(lambda: self.engine.answered(call_id, "fake-" + call_id))
        else:
            self.engine.spawn(lambda: self.engine.hung_up(call_id, status))
        return "fake-" + call_id

    def hang_up(self, provider_id, ringing=False):
        self.hung.append(provider_id)

    def verify(self, url, headers, params):
        return None

    def dial_staff(self, call_id, to, room, ring_timeout):
        self.staff.append((call_id, to, room, ring_timeout))
        return self.results.get(to, "answered")

    def transfer(self, call_id, room, to_room):
        self.bridged.append((call_id, room, to_room))
        self.engine.hung_up(call_id, "completed")

    def drop_staff(self, call_id, room):
        self.dropped.append(call_id)


class FakeChannel:
    def __init__(self, turns, played):
        self.turns, self.played = turns, played

    def listen(self, timeout):
        return self.turns.pop(0) if self.turns else None

    def play(self, audio):
        self.played.append(audio)

    def left(self):  # a scripted caller leaves when the script is over
        return not self.turns

    def close(self):
        pass


class FakeMedia:
    """A scripted caller: every room hears the current script, a list of caller turns (text, or None for
    silence). FakeSpeech turns the text into 'audio' and back."""

    def __init__(self, script=("What are the fees?", "Thank you, bye")):
        self.script, self.rooms, self.played = list(script), [], {}

    def create_room(self, room):
        self.rooms.append(room)

    def sip_uri(self, room):
        return "sip:" + room + "@fake.invalid"

    def connect(self, room):
        turns = [None if t is None else t.encode() for t in self.script]
        return FakeChannel(turns, self.played.setdefault(room, []))


class FakeSpeech:
    def transcribe(self, audio, language):
        return audio.decode()

    def speak(self, text, language):
        return text.encode()


class FakeBrain:
    """Replies with `reply(system, turns)`. By default it hands over on any question and suggests Callback."""

    def __init__(self, reply=None):
        self.calls = []
        self.reply = reply or (lambda system, turns: "Callback" if system.startswith("Classify") else "HANDOFF")

    def chat(self, system, turns):
        self.calls.append((system, turns))
        return self.reply(system, turns)
