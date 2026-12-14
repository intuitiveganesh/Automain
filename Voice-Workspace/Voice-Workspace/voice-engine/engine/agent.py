"""The conversation loop for one answered call.

Deterministic first: the agent's escalation rules and approved answers decide with the same matching as the
app's practice calls (knowledge.py, copied unchanged). An unmatched question gets the fallback answer, unless
VOICE_ENGINE_BRAIN=answers lets the Brain, an AI model, answer inside a system prompt built from the agent's own
approved text; a Brain reply with any number, amount or percentage the approved text does not contain is replaced
by the fallback answer. At the end the Brain may suggest the outcome, which is kept only if it is in the
workspace's list; anything else is Escalated.
"""
import re
import time
from dataclasses import dataclass, field

from . import knowledge, language as languages

# What the agent says when it hands the caller to a person: identical to the app's business.HANDOFF.
HANDOFF = {"English": "A member of our team will call you back soon.",
           "Hindi": "हमारी टीम का एक सदस्य जल्द ही आपको वापस कॉल करेगा।",
           "Marathi": "आमच्या टीममधील एक सदस्य लवकरच तुम्हाला परत कॉल करेल."}
FAREWELL = {"English": "Thank you for calling. Goodbye.",
            "Hindi": "कॉल करने के लिए धन्यवाद। नमस्ते।",
            "Marathi": "फोन केल्याबद्दल धन्यवाद. नमस्कार."}
# Words that end the call, matched like knowledge keywords. To confirm with the owner per language.
GOODBYE = {"English": ["bye", "goodbye"], "Hindi": ["अलविदा", "बाय"], "Marathi": ["बाय", "निरोप"]}
UNSURE = "HANDOFF"  # the Brain's word for "hand this call to a person"
DIGITS = re.compile(r"\d+")
# Number words (English, Hindi, Marathi), currency and percentage words: a Brain reply may use one only if the
# approved text does. Matched as whole words after knowledge.words() folding (so हज़ार is हजार).
NUMBERISH = set(knowledge.words(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand lakh lakhs "
    "crore crores million billion half quarter dozen first second third rupee rupees rs inr percent percentage "
    "discount "
    "एक दो तीन चार पांच पाँच छह छः सात आठ नौ दस ग्यारह बारह बीस पच्चीस तीस चालीस पचास साठ सत्तर अस्सी नब्बे सौ "
    "हज़ार हजार लाख करोड़ आधा डेढ़ ढाई रुपये रुपए रुपया रु प्रतिशत छूट "
    "दोन पाच सहा नऊ दहा अकरा बारा वीस पंचवीस चाळीस पन्नास ऐंशी नव्वद शंभर कोटी अर्धा दीड अडीच रुपयांचा रुपयांची "
    "रुपयांनी टक्के टक्का सवलत"))
SYMBOLS = ("₹", "%", "$", "€", "£")
LONGEST = 400  # characters the Brain may say in one turn


@dataclass
class Result:
    transcript: list = field(default_factory=list)
    outcome: str = "Escalated"
    reason: str | None = None  # why it was escalated; engine-side only, never caller words
    language: str | None = None  # the language the call ended in (detected, or the intent's)
    notes: list = field(default_factory=list)  # language notes for the call's reason; fixed text only
    ended: str = ""  # goodbye, escalated, silence, max_duration, hangup or error


def system_prompt(profile, language):
    answers = "\n".join(f"- Q: {e['question']}\n  A: {e['answer']}" for e in profile["knowledge"]) or "- (none)"
    return (f"You are a phone assistant. The call opened with: \"{profile['greeting']}\"\n"
            f"Reply in {language} only, in at most two short sentences that read well aloud.\n"
            f"Approved answers:\n{answers}\n"
            f"If no approved answer fits, reply exactly: {profile['answer']}\n"
            "Never invent fees, prices, dates, times, names, offers or policies; use only facts in the approved answers.\n"
            "Write every number in digits, exactly as the approved answers write it.\n"
            f"If you are unsure, or the caller wants a person, reply with only the word {UNSURE}.")


def numbers(text):
    """The digits, number words, currency or percentage words and symbols in `text`."""
    return (set(DIGITS.findall(text)) | (set(knowledge.words(text)) & NUMBERISH)
            | {symbol for symbol in SYMBOLS if symbol in text})


def guarded(reply, profile):
    """The Brain's reply, or the fallback answer when it is empty, too long or has a number, amount or
    percentage in any form that the approved text does not (a fee, date or discount it may have invented)."""
    approved = " ".join([profile["greeting"], profile["answer"], *(e["answer"] for e in profile["knowledge"])])
    if not reply or len(reply) > LONGEST or not numbers(reply) <= numbers(approved):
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


def converse(profile, language, channel, speech, brain, ended, clock=time.monotonic, max_seconds=600, silence=10,
             brain_answers=False, detect=False):
    """Run the call until goodbye, escalation, silence, hang-up or max duration. Never raises: a failure ends the
    call as Escalated and keeps the transcript so far. Without `brain_answers` an unmatched question gets the
    fallback answer and the Brain only suggests the outcome. `detect` (inbound) takes the language from the
    caller's first turn; any call may change language once (language.py)."""
    result, turns, start = Result(language=language), [], clock()
    tracker = languages.Tracker(profile["languages"], language, detect)
    result.notes = tracker.notes

    def say(text, spoken=None):
        result.transcript.append({"speaker": "agent", "text": text})
        channel.play(speech.speak(text, spoken or language))

    def escalate(reason):
        say(HANDOFF.get(language, HANDOFF["English"]))
        result.outcome, result.reason, result.ended = "Escalated", reason, "escalated"
        return result

    try:
        for line, spoken in languages.opening(profile, language, detect):
            say(line, spoken)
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
            text, heard = languages.transcribe(speech, audio, language, detect)
            text = text.strip()
            if not text:
                continue
            result.transcript.append({"speaker": "caller", "text": text})
            language = result.language = tracker.hear(text, heard)  # say() and escalate() speak it from here on
            # Goodbye words of every language of the profile: "ok bye" ends a Hindi call too.
            bye = said(text, [word for name in profile["languages"] for word in GOODBYE.get(name, [])])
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
            elif not brain_answers:
                reply = profile["answer"]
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
