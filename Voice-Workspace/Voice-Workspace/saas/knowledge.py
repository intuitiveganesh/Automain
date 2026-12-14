"""Approved answers and escalation rules for practice calls. Pure and deterministic: no AI call, no network.

Live answers come from the external voice engine. These rules only drive the practice simulator, so owners
can see which approved answer a caller's words would reach and when a call goes to a person.
"""
import re
import unicodedata

# Latin words, digits and Devanagari letters with their vowel signs. The danda (।, ॥) ends a word.
WORD = re.compile(r"[\wऀ-ॣ०-ॿ]+")
DEVANAGARI = re.compile(r"[ऀ-ॿ]")


# Callers type फ़ीस and फीस interchangeably, and zero-width joiners only change how letters are drawn.
FOLD = str.maketrans("", "", "\u093c\u200c\u200d")


def words(text):
    # Decompose first so letters like ऱ and फ़ split into base letter plus nukta, fold, then recompose.
    folded = unicodedata.normalize("NFD", text).casefold().translate(FOLD)
    return WORD.findall(unicodedata.normalize("NFC", folded))


def suffixed(word, keyword):
    """A Devanagari word with a suffix after the keyword. A virama next would change the keyword's last letter
    (दर is not दर्द), and digits stay whole numbers (१० is not १०००). Nukta is folded away before this."""
    return (DEVANAGARI.match(keyword) is not None and word.startswith(keyword) and not keyword[-1].isdigit()
            and word[len(keyword)] != "\u094d")


def contains(haystack, phrase):
    """Whole-word phrase match. A Devanagari word may carry a suffix (फीस matches फीसबद्दल), a Latin word may not."""
    n = len(phrase)
    if not n:
        return False
    for start in range(len(haystack) - n + 1):
        window = haystack[start:start + n]
        if all(h == p or suffixed(h, p) for h, p in zip(window, phrase)):
            return True
    return False


def match(config, utterance):
    """The knowledge entry with the most keyword hits (its question counts as one more), first in list on a tie."""
    said = words(utterance)
    best, score = None, 0
    for entry in config.get("knowledge", []):
        hits = sum(contains(said, words(k)) for k in entry.get("keywords", []))
        hits += contains(said, words(entry["question"]))
        if hits > score:
            best, score = entry, hits
    return best


def escalate(config, utterance, matched):
    """Why the call goes to a person, or None. An escalation keyword wins over a matched answer."""
    rules = config.get("escalation") or {}
    said = words(utterance)
    for keyword in rules.get("keywords", []):
        if contains(said, words(keyword)):
            return "Caller said “" + keyword + "”"
    if rules.get("on_unanswered") and matched is None:
        return "No approved answer matched"
    return None
