"""Settings from the environment. Off unless configured: VOICE_ENGINE_MODE has no default. Fake mode uses fake
providers that never reach a phone or a vendor, talks only to an app on this machine, and sends that app no events
unless VOICE_ENGINE_FAKE_EVENTS=1 (the app would bill them). Live mode needs every vendor key and refuses to start
without them. Secrets come only from the environment and are never logged."""
import importlib.util
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

# Languages the Speech adapters can hear and speak, with Sarvam's language codes.
LANGUAGES = {"English": "en-IN", "Hindi": "hi-IN", "Marathi": "mr-IN"}
TENANT = r"[a-zA-Z0-9_-]{1,64}"
PROFILE = r"[a-zA-Z0-9_-]{1,64}@draft"  # the app's rule for VOICE_CP_PROFILE
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
ROOT = Path(__file__).resolve().parent.parent

Keyword = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Greeting = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Entry(Strict):
    id: str = ""
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=800)]
    keywords: list[Keyword] = Field(default=[], max_length=10)


class Escalation(Strict):
    keywords: list[Keyword] = Field(default=[], max_length=20)
    on_unanswered: bool = False


class Hours(Strict):
    """A daily window in IST, start hour inclusive, end hour exclusive."""
    start: int = Field(ge=0, le=23)
    end: int = Field(ge=1, le=24)

    @model_validator(mode="after")
    def ordered(self):
        if self.start >= self.end:
            raise ValueError("hours must start before they end")
        return self


class Transfer(Strict):
    """Warm transfer on escalation: the staff number (E.164, inside VOICE_ENGINE_ALLOWED_PREFIXES when used), the
    IST hours it is staffed, and whether the staff member hears a spoken summary before the bridge."""
    number: Annotated[str, StringConstraints(pattern=r"^\+[1-9][0-9]{7,14}$")]
    hours: Hours
    announce: bool = True


class Profile(Strict):
    """One agent: the app's agent config as saved (name, provider, model, active, greeting, answer, knowledge,
    escalation) plus the workspace's language and outcome names, an optional transfer for inbound calls, and
    optional per-language greetings (engine only: an inbound call opens with those of its first two languages,
    see language.py)."""
    name: str = ""
    provider: str = "LiveKit"
    model: Literal["Gemini", "OpenAI"] = "Gemini"
    active: bool = True
    greeting: str = Field(min_length=1, max_length=300)
    greetings: dict[Name, Greeting] = {}
    answer: str = Field(min_length=1, max_length=800)
    knowledge: list[Entry] = Field(default=[], max_length=50)
    escalation: Escalation = Escalation()
    languages: list[Name] = Field(min_length=1)
    outcomes: list[Name] = Field(min_length=1)
    transfer: Transfer | None = None

    @model_validator(mode="after")
    def known(self):
        if "Escalated" not in self.outcomes:
            raise ValueError("outcomes must include Escalated")
        if unknown := [name for name in self.languages if name not in LANGUAGES]:
            raise ValueError("no speech support for " + ", ".join(unknown))
        if extra := [name for name in self.greetings if name not in self.languages]:
            raise ValueError("greetings for languages the profile does not have: " + ", ".join(extra))
        return self


# Vendor keys each live adapter needs. The Brain keys depend on the models the profiles use.
VENDOR = {"telephony": ["PLIVO_AUTH_ID", "PLIVO_AUTH_TOKEN", "PLIVO_FROM_NUMBER"],
          "media": ["LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "LIVEKIT_SIP_HOST"],
          "speech": ["SARVAM_API_KEY"],
          "Gemini": ["GEMINI_API_KEY"], "OpenAI": ["OPENAI_API_KEY"]}


@dataclass(frozen=True)
class Settings:
    mode: str
    fake_events: bool  # fake mode only: whether events reach the app
    brain_answers: bool  # VOICE_ENGINE_BRAIN=answers lets the guarded Brain answer unmatched questions
    prefixes: tuple  # destination number prefixes a live call may dial
    tenant: str
    secret: str
    app_url: str
    public_url: str
    db: Path
    profiles: dict  # profile name -> Profile.model_dump(), the shape knowledge.py reads
    inbound_profile: str | None
    max_seconds: int
    silence_seconds: int
    transfers: bool  # warm transfers can be placed: always in fake mode, with LIVEKIT_SIP_TRUNK_ID in live mode
    ring_seconds: int  # how long a staff number rings before the caller is promised a call back
    env: dict  # vendor settings, read only by the live adapters


def root_url(value, name, loopback_http=False):
    """A fixed service root: https, or http on a loopback host only when allowed. No credentials, query or fragment."""
    target = urlsplit(value)
    plain = loopback_http and target.scheme == "http" and target.hostname in LOOPBACK
    if (target.scheme != "https" and not plain) or not target.hostname or target.username or target.password \
            or target.query or target.fragment:
        raise ValueError(name + " must be a fixed https:// root (http:// only for a loopback app)")
    return value.rstrip("/")


def number(env, name, default, low, high):
    raw = env.get(name, str(default))
    if not re.fullmatch(r"[0-9]{1,6}", raw) or not low <= int(raw) <= high:
        raise ValueError(f"{name} must be a whole number from {low} to {high}")
    return int(raw)


def load(env=None):
    """Validated settings, or ValueError naming what is missing or wrong (never a value)."""
    env = dict(os.environ if env is None else env)
    mode = env.get("VOICE_ENGINE_MODE", "")
    if mode not in ("fake", "live"):
        raise ValueError("VOICE_ENGINE_MODE must be set to fake or live")
    brain = env.get("VOICE_ENGINE_BRAIN", "off")
    if brain not in ("off", "answers"):
        raise ValueError("VOICE_ENGINE_BRAIN must be off or answers")
    prefixes = tuple(p.strip() for p in env.get("VOICE_ENGINE_ALLOWED_PREFIXES", "+91").split(","))
    if not all(re.fullmatch(r"\+[1-9][0-9]{0,13}", p) for p in prefixes):
        raise ValueError("VOICE_ENGINE_ALLOWED_PREFIXES must be comma-separated prefixes like +91")
    missing = [n for n in ("VOICE_ENGINE_TENANT", "VOICE_ENGINE_SECRET", "VOICE_ENGINE_APP_URL",
                           "VOICE_ENGINE_PROFILES") if not env.get(n)]
    if missing:
        raise ValueError("Missing settings: " + ", ".join(missing))
    if not re.fullmatch(TENANT, env["VOICE_ENGINE_TENANT"]):
        raise ValueError("VOICE_ENGINE_TENANT must match " + TENANT)
    if len(env["VOICE_ENGINE_SECRET"]) < 16:
        raise ValueError("VOICE_ENGINE_SECRET must be at least 16 characters")
    try:
        raw = json.loads(Path(env["VOICE_ENGINE_PROFILES"]).read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not raw or not all(re.fullmatch(PROFILE, k) for k in raw):
            raise ValueError("VOICE_ENGINE_PROFILES must map profile names like assistant@draft to agents")
        profiles = {k: Profile.model_validate(v).model_dump() for k, v in raw.items()}
    except (OSError, json.JSONDecodeError, ValidationError) as error:
        raise ValueError("VOICE_ENGINE_PROFILES is not a readable, valid profiles file: " + type(error).__name__) from None
    inbound = env.get("VOICE_ENGINE_INBOUND_PROFILE") or None
    if inbound and inbound not in profiles:
        raise ValueError("VOICE_ENGINE_INBOUND_PROFILE names no profile in the profiles file")
    public = env.get("VOICE_ENGINE_PUBLIC_URL", "")
    if mode == "live":
        needed = ["VOICE_ENGINE_PUBLIC_URL", *VENDOR["telephony"], *VENDOR["media"], *VENDOR["speech"]]
        for model in sorted({p["model"] for p in profiles.values()}):
            needed += VENDOR[model]
        if missing := [n for n in needed if not env.get(n)]:
            raise ValueError("Live mode needs: " + ", ".join(missing))
        public = root_url(public, "VOICE_ENGINE_PUBLIC_URL")
        root_url(env["LIVEKIT_URL"].replace("wss://", "https://", 1), "LIVEKIT_URL")
        if importlib.util.find_spec("livekit") is None:
            raise ValueError("Live mode needs the LiveKit SDK: pip install -r requirements-livekit.txt")
    app_url = root_url(env["VOICE_ENGINE_APP_URL"], "VOICE_ENGINE_APP_URL", loopback_http=True)
    if mode == "fake" and urlsplit(app_url).hostname not in LOOPBACK:
        raise ValueError("Fake mode talks only to an app on this machine: use a 127.0.0.1 or localhost VOICE_ENGINE_APP_URL")
    return Settings(mode=mode, fake_events=mode == "fake" and env.get("VOICE_ENGINE_FAKE_EVENTS") == "1",
                    brain_answers=brain == "answers", prefixes=prefixes,
                    tenant=env["VOICE_ENGINE_TENANT"], secret=env["VOICE_ENGINE_SECRET"], app_url=app_url,
                    public_url=public.rstrip("/") or "http://fake.invalid",
                    db=Path(env.get("VOICE_ENGINE_DB") or ROOT / "data" / "engine.sqlite3"),
                    profiles=profiles, inbound_profile=inbound,
                    max_seconds=number(env, "VOICE_ENGINE_MAX_SECONDS", 600, 30, 3600),
                    silence_seconds=number(env, "VOICE_ENGINE_SILENCE_SECONDS", 10, 2, 60),
                    transfers=mode == "fake" or bool(env.get("LIVEKIT_SIP_TRUNK_ID")),
                    ring_seconds=number(env, "VOICE_ENGINE_TRANSFER_RING_SECONDS", 25, 5, 60),
                    env={k: v for k, v in env.items() if k.split("_")[0] in ("PLIVO", "LIVEKIT", "SARVAM", "GEMINI", "OPENAI")})
