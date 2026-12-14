"""Which language a call runs in. Deterministic: no AI call decides it.

Inbound calls open with the profile's neutral greeting and take their language from the caller's first confident
turn among the first DETECT_TURNS. Outbound calls keep the intent's language. Either way the language may change
once more, and only after two caller turns in a row clearly in the same other language; it never changes back.
On inbound calls a turn's language is the speech provider's language identification when it has one and names an
allowed language (but it alone never moves a call between Hindi and Marathi), else the script-and-word check
below; outbound calls use the check only. Only the profile's languages are ever picked; when unsure the call keeps
its language and the call's reason says why (fixed text only, never the caller's words).
"""
from . import knowledge

DEVANAGARI = knowledge.DEVANAGARI
MIN_WORDS = 2  # a turn with fewer words in Latin or Devanagari letters ("hello", "हाँ", "45000") is too short
DETECT_TURNS = 3  # inbound: caller turns tried for a confident language before keeping the first language
BOTH = ("Hindi", "Marathi")  # the Devanagari languages: only the word check may move a call between them

# Frequent Devanagari function words that tell Marathi from Hindi, matched as whole words after knowledge.words()
# folding. Words both languages use are left out on purpose: का (Hindi "of", Marathi "why"/question particle),
# की, तो, हो, जी, ना, एक, हां/हाँ (Marathi "हां बोला", "yes, go on") and रहा/रही/रहे (Marathi "stay"). To confirm
# with a Marathi and a Hindi speaker.
MARATHI = set(knowledge.words(
    "आहे आहेत आहोत आहात नाही मला मी तुम्ही तुम्हाला तुमचा तुमची तुमचे आम्ही आम्हाला माझा माझी माझे काय कसे कशी "
    "किती पाहिजे सांगा आणि मध्ये बद्दल हवी हवे कधी कुठे होय नको पण"))
HINDI = set(knowledge.words(
    "है हैं हूँ हूं नहीं नही मुझे मैं आप आपको आपका आपकी आपके क्या कितना कितनी कितने चाहिए बताइए बताइये बताओ बताएं "
    "और में कैसे कब कहाँ कहां लेकिन मेरा मेरी मेरे था थी"))
# Hindi written in Latin script (Hinglish). Two or more of these make a Latin-script turn Hindi; one alone is
# mixed (Indian English often has a "ji" or "acha"). English words are left out on purpose: main, me, hi, to, ho,
# par, mere, the, us, and matlab (MATLAB); abhi too, a common first name. Romanised Marathi (mala, ahe) is not
# covered yet.
HINGLISH = set(knowledge.words(
    "hai hain nahi nahin kya kaise kaisa kab kahan kitna kitni kitne mujhe mujhko aap aapka aapki aapke apka apki "
    "mera meri chahiye chahie batao bataiye bataye kijiye karna karo haan theek thik accha acha achha kyun kyon aur "
    "bhi lekin"))


def scripts(text):
    """The turn's words in Devanagari and in Latin letters. Digits and other scripts are neither."""
    said = knowledge.words(text)
    return [w for w in said if DEVANAGARI.search(w)], [w for w in said if any("a" <= c <= "z" for c in w)]


def identify(text, allowed):
    """(language, None) when the turn is clearly in one of `allowed`, else (None, why) with a fixed reason."""
    hindi_script, latin = scripts(text)
    if len(hindi_script) + len(latin) < MIN_WORDS:
        return None, "too short"
    if min(len(hindi_script), len(latin)) * 3 > len(hindi_script) + len(latin):
        return None, "mixed scripts"
    if len(hindi_script) > len(latin):
        marathi, hindi = sum(w in MARATHI for w in hindi_script), sum(w in HINDI for w in hindi_script)
        if marathi and hindi:
            return None, "Hindi and Marathi words"
        if not (marathi or hindi):
            either = [name for name in ("Hindi", "Marathi") if name in allowed]
            if len(either) != 1:
                return None, "no Hindi or Marathi marker words"
            heard = either[0]  # Devanagari, and only one Devanagari language is allowed
        else:
            heard = "Marathi" if marathi else "Hindi"
    else:
        hits = sum(w in HINGLISH for w in latin)
        if hits == 1:
            return None, "mixed English and Hindi"
        heard = "Hindi" if hits else "English"
    return (heard, None) if heard in allowed else (None, heard + " is not set up for this agent")


def transcribe(speech, audio, language, detect):
    """The turn's text and the provider's language for it. On an inbound call (`detect`) a speech adapter with
    language identification (`detect_language`) is used for every turn, so a later change can be heard too.
    Otherwise, and always on outbound calls, the turn is transcribed in the call's current language."""
    if detect and hasattr(speech, "detect_language"):
        return speech.detect_language(audio)
    return speech.transcribe(audio, language), None


def opening(profile, language, detect):
    """The first lines, each with the language to speak it in: the greeting for `language` (else the profile's
    single greeting) and, on an inbound call (`detect`), the greeting for the profile's second language when it is
    set, so the caller can answer in either."""
    greetings = profile.get("greetings") or {}  # optional; absent in a profile not loaded through config
    lines = [(greetings.get(language) or profile["greeting"], language)]
    second = [name for name in profile["languages"][1:2] if name in greetings and name != language]
    return lines + [(greetings[name], name) for name in second] if detect else lines


class Tracker:
    """The call's current language and the notes for its reason. `detect` (inbound) takes the language from the
    first confident caller turn among the first DETECT_TURNS; after that, one change at most, after two turns in a
    row in the same other language."""

    def __init__(self, allowed, language, detect):
        self.allowed, self.language, self.detect = allowed, language, DETECT_TURNS if detect else 0
        self.switched, self.streak, self.notes = False, [], []

    def judge(self, text, provider):
        """(language, None) for one turn, or (None, why). The provider's language counts only if it is allowed and
        the turn has two words in letters; it alone never moves a call between Hindi and Marathi, nor overrides
        words that say the other one."""
        words, why = identify(text, self.allowed)
        if provider not in self.allowed or sum(map(len, scripts(text))) < MIN_WORDS:
            return words, why
        if provider in BOTH and words != provider and (words in BOTH or self.language in BOTH):
            return None, "speech and words disagree on Hindi or Marathi"
        return provider, None

    def hear(self, text, provider=None):
        """Update from one caller turn (its text and the provider's language, if any); returns the language."""
        heard, why = self.judge(text, provider)
        if self.detect:  # inbound, still looking for a confident turn
            self.detect -= 1
            if heard:
                self.language, self.detect = heard, 0
                self.notes.clear()  # an earlier unsure turn no longer matters
            else:  # only the latest reason is kept; detection turns never carry a change note
                self.notes[:] = [f"Language unsure ({why}); kept {self.language}"]
            return self.language
        if self.switched or heard in (None, self.language):
            self.streak = []
            return self.language
        self.streak = [*self.streak, heard] if self.streak[-1:] == [heard] else [heard]
        if len(self.streak) == 2:
            self.notes.append(f"Language changed from {self.language} to {heard}")
            self.language, self.switched, self.streak = heard, True, []
        return self.language
