"""The conversation loop for one answered call.

Deterministic first: the agent's escalation rules and approved answers decide with the same matching as the
app's practice calls (knowledge.py, copied unchanged). Only when neither applies does the Brain, an AI model,
answer, inside a system prompt built from the agent's own approved text; a reply with a number the approved text
does not contain is replaced by the fallback answer. At the end the Brain may suggest the outcome, which is kept
only if it is in the workspace's list; anything else is Escalated.
"""
import re
import time
from dataclasses import dataclass, field

from . import knowledge

# What the agent says when it hands the caller to a person: identical to the app's business.HANDOFF.
HANDOFF = {"English": "Let me connect you with a member of our team.",
           "Hindi": "मैं आपको हमारी टीम के एक सदस्य से जोड़ रहा हूँ।",
           "Marathi": "मी तुम्हाला आमच्या टीममधील एका सदस्याशी जोडत आहे."}
FAREWELL = {"English": "Thank you for calling. Goodbye.",
            "Hindi": "कॉल करने के लिए धन्यवाद। नमस्ते।",
            "Marathi": "फोन केल्याबद्दल धन्यवाद. नमस्कार."}
# Words that end the call, matched like knowledge keywords. To confirm with the owner per language.
GOODBYE = {"English": ["bye", "goodbye"], "Hindi": ["अलविदा", "बाय"], "Marathi": ["बाय", "निरोप"]}
UNSURE = "HANDOFF"  # the Brain's word for "hand this call to a person"
DIGITS = re.compile(r"\d+")
LONGEST = 400  # characters the Brain may say in one turn


@dataclass
class Result:
    transcript: list = field(default_factory=list)
    outcome: str = "Escalated"
    reason: str | None = None  # why it was escalated; engine-side only, never caller words
    ended: str = ""  # goodbye, escalated, silence, max_duration, hangup or error


def system_prompt(profile, language):
    answers = "\n".join(f"- Q: {e['question']}\n  A: {e['answer']}" for e in profile["knowledge"]) or "- (none)"
    return (f"You are a phone assistant. The call opened with: \"{profile['greeting']}\"\n"
            f"Reply in {language} only, in at most two short sentences that read well aloud.\n"
            f"Approved answers:\n{answers}\n"
            f"If no approved answer fits, reply exactly: {profile['answer']}\n"
            "Never invent fees, prices, dates, times, names, offers or policies; use only facts in the approved answers.\n"
            f"If you are unsure, or the caller wants a person, reply with only the word {UNSURE}.")


def guarded(reply, profile):
    """The Brain's reply, or the fallback answer when it is empty, too long or names a number not in the
    approved text (a fee or a date it may have invented)."""
    approved = " ".join([profile["greeting"], profile["answer"], *(e["answer"] for e in profile["knowledge"])])
    if not reply or len(reply) > LONGEST or not set(DIGITS.findall(reply)) <= set(DIGITS.findall(approved)):
        return profile["answer"]
    return reply


def classify(profile, transcript, brain):
    """The Brain's suggested outcome if it is one of the workspace's names, else Escalated with a reason."""
    allowed = profile["outcomes"]
    system = ("Classify this phone call. Reply with exactly one of: " + ", ".join(allowed)
              + ". If you are unsure, reply Escalated.")
    text = "\n".join(f"{line['speaker']}: {line['text']}" for line in transcript)
    try:
        name = brain.chat(system, [{"role": "user", "text": text}]).strip().strip(".").strip()
    except Exception:  # any vendor failure: a person reviews the call
        return "Escalated", "Outcome not classified"
    return (name, None) if name in allowed else ("Escalated", "Suggested outcome not in the list")


def said(text, phrases):
    heard = knowledge.words(text)
    return any(knowledge.contains(heard, knowledge.words(p)) for p in phrases)


def converse(profile, language, channel, speech, brain, ended, clock=time.monotonic, max_seconds=600, silence=10):
    """Run the call until goodbye, escalation, silence, hang-up or max duration. Never raises: a failure ends the
    call as Escalated and keeps the transcript so far."""
    result, turns, start = Result(), [], clock()

    def say(text):
        result.transcript.append({"speaker": "agent", "text": text})
        channel.play(speech.speak(text, language))

    def escalate(reason):
        say(HANDOFF.get(language, HANDOFF["English"]))
        result.outcome, result.reason, result.ended = "Escalated", reason, "escalated"
        return result

    try:
        say(profile["greeting"])
        while True:
            left = max_seconds - (clock() - start)
            if ended():
                result.ended = "hangup"
                break
            if left <= 0:
                result.ended = "max_duration"
                break
            audio = channel.listen(min(silence, left))
            if audio is None:
                result.ended = "hangup" if ended() else "silence"
                break
            text = speech.transcribe(audio, language).strip()
            if not text:
                continue
            result.transcript.append({"speaker": "caller", "text": text})
            bye = said(text, GOODBYE.get(language, GOODBYE["English"]))
            entry = knowledge.match(profile, text)
            # A goodbye is not an unanswered question: {} keeps on_unanswered quiet, keywords still escalate.
            if reason := knowledge.escalate(profile, text, entry or ({} if bye else None)):
                return escalate(reason)
            if bye:
                say(FAREWELL.get(language, FAREWELL["English"]))
                result.ended = "goodbye"
                break
            if entry:
                reply = entry["answer"]
            else:
                try:
                    reply = brain.chat(system_prompt(profile, language), turns + [{"role": "user", "text": text}])
                except Exception:  # any vendor failure: hand over rather than guess
                    return escalate("Assistant unavailable")
                if reply.strip() == UNSURE:
                    return escalate("Assistant was unsure")
                reply = guarded(reply.strip(), profile)
            turns += [{"role": "user", "text": text}, {"role": "assistant", "text": reply}]
            say(reply)
    except Exception as error:  # speech or media failed mid-call
        result.outcome, result.reason, result.ended = "Escalated", "Call error: " + type(error).__name__, "error"
        return result
    result.outcome, result.reason = classify(profile, result.transcript, brain)
    return result
