"""The call's language: the script-and-word check, inbound detection, one change at most, outbound calls and the
speech provider's language identification. Fake providers only; fictional numbers and text."""
import json
import unittest

import httpx

from engine import agent, config, language, providers, real
from tests.helpers import NUMBER, PROFILE, Base

FEE = "The course fee is 45000 rupees for the year."
HOURS = "We are open from 9 am to 6 pm, Monday to Saturday."
ALL = ["English", "Marathi", "Hindi"]


class Identify(unittest.TestCase):
    def check(self, text, expected, allowed=ALL):
        self.assertEqual(language.identify(text, allowed), expected, text)

    def test_english_hindi_and_marathi(self):
        self.check("What are the fees for the course?", ("English", None))
        self.check("मुझे फीस के बारे में बताइए", ("Hindi", None))
        self.check("मला फीस किती आहे ते सांगा", ("Marathi", None))
        self.check("मला admission बद्दल माहिती हवी आहे", ("Marathi", None))  # an English loanword is fine
        self.check("फ़ीस कितनी है", ("Hindi", None))  # nukta folded like the matcher

    def test_hinglish_needs_two_hindi_words(self):
        self.check("fees kitni hai batao", ("Hindi", None))
        self.check("mujhe admission chahiye", ("Hindi", None))
        self.check("what is the fees acha", (None, "mixed English and Hindi"))
        self.check("mala fees sanga please", ("English", None))  # romanised Marathi is not covered (README)
        self.check("Do you have a MATLAB course, abhi?", ("English", None))  # a course and a first name
        self.check("I am Abhi, kab is the batch?", (None, "mixed English and Hindi"))

    def test_short_or_mixed_turns_are_unsure(self):
        self.check("Hello", (None, "too short"))
        self.check("नमस्ते", (None, "too short"))
        self.check("45000 ok", (None, "too short"))  # digits are not words of a language
        self.check("admission fees बद्दल सांगा", (None, "mixed scripts"))
        self.check("मला फीस बताइए", (None, "Hindi and Marathi words"))
        self.check("फीस संरचना", (None, "no Hindi or Marathi marker words"))
        self.check("हां बोला", (None, "no Hindi or Marathi marker words"))  # Marathi "yes, go on" is not Hindi
        self.check("வணக்கம் எப்படி இருக்கீங்க", (None, "too short"))  # Tamil: neither script

    def test_only_allowed_languages_are_picked(self):
        self.check("मला फीस किती आहे ते सांगा", (None, "Marathi is not set up for this agent"), ["English", "Hindi"])
        self.check("What are the fees for the course?", (None, "English is not set up for this agent"),
                   ["Marathi", "Hindi"])
        # Devanagari without marker words is the one Devanagari language the agent has.
        self.check("फीस संरचना", ("Hindi", None), ["English", "Hindi"])

    def test_word_lists_do_not_overlap(self):
        self.assertEqual(language.MARATHI & language.HINDI, set())
        for shared in ("का", "की", "तो", "हो", "जी", "हां", "हाँ"):  # both languages use them
            self.assertNotIn(shared, language.MARATHI | language.HINDI)
        for english in ("main", "me", "hi", "to", "mere", "the", "matlab", "abhi"):
            self.assertNotIn(english, language.HINGLISH)


class Tracker(unittest.TestCase):
    def test_inbound_takes_the_first_turn_and_changes_once_after_two_turns_in_a_row(self):
        track = language.Tracker(ALL, "English", detect=True)
        self.assertEqual(track.hear("मुझे फीस के बारे में बताइए"), "Hindi")
        self.assertEqual(track.hear("What are the fees please?"), "Hindi")  # one turn is not enough
        self.assertEqual(track.hear("मुझे फीस बताइए"), "Hindi")
        self.assertEqual(track.hear("What are the fees please?"), "Hindi")
        self.assertEqual(track.hear("Tell me the hours"), "English")  # two in a row
        self.assertEqual(track.hear("मुझे फीस बताइए"), "English")
        self.assertEqual(track.hear("मुझे फीस के बारे में बताइए"), "English")  # never back
        self.assertEqual(track.notes, ["Language changed from Hindi to English"])

    def test_an_unsure_turn_breaks_the_row(self):
        track = language.Tracker(ALL, "English", detect=False)
        for text in ("मला फीस सांगा", "हो", "मला वेळ सांगा"):
            self.assertEqual(track.hear(text), "English")
        self.assertEqual(track.hear("मला फी किती आहे"), "Marathi")

    def test_two_turns_must_be_the_same_other_language(self):
        track = language.Tracker(ALL, "English", detect=False)
        self.assertEqual(track.hear("मला फीस सांगा"), "English")
        self.assertEqual(track.hear("मुझे फीस बताइए"), "English")  # Marathi then Hindi is no row

    def test_provider_language_wins_when_allowed_and_the_turn_is_long_enough(self):
        track = language.Tracker(ALL, "English", detect=True)
        self.assertEqual(track.hear("mala fees sanga", "Marathi"), "Marathi")
        track = language.Tracker(["English", "Hindi"], "English", detect=True)
        self.assertEqual(track.hear("मुझे फीस बताइए", "Marathi"), "Hindi")  # not allowed: the text decides
        track = language.Tracker(ALL, "English", detect=True)
        self.assertEqual(track.hear("हाँ", "Hindi"), "English")  # too short even for the provider
        self.assertEqual(track.notes, ["Language unsure (too short); kept English"])
        track = language.Tracker(ALL, "English", detect=True)
        self.assertEqual(track.hear("45000 1", "Hindi"), "English")  # digits are not words, for the provider too
        self.assertEqual(track.notes, ["Language unsure (too short); kept English"])

    def test_the_provider_alone_never_moves_a_call_between_hindi_and_marathi(self):
        track = language.Tracker(ALL, "English", detect=True)
        self.assertEqual(track.hear("मुझे फीस बताइए", "Marathi"), "English")  # words say Hindi: no answer this turn
        self.assertEqual(track.notes, ["Language unsure (speech and words disagree on Hindi or Marathi); kept English"])
        self.assertEqual(track.hear("फीस संरचना", "Hindi"), "Hindi")  # no marker words: the provider decides
        for _ in range(2):  # a Hindi call; the provider says Marathi but the words do not
            self.assertEqual(track.hear("फीस संरचना", "Marathi"), "Hindi")
        for _ in range(2):  # the words agree: two in a row change it
            track.hear("मला फीस किती आहे", "Marathi")
        self.assertEqual(track.language, "Marathi")

    def test_inbound_detects_on_the_first_confident_turn_of_three(self):
        track = language.Tracker(ALL, "English", detect=True)
        self.assertEqual(track.hear("Hello?"), "English")
        self.assertEqual(track.hear("हॅलो"), "English")
        self.assertEqual(track.hear("मुझे फीस के बारे में बताइए"), "Hindi")  # third turn, first confident one
        self.assertEqual(track.notes, [])
        track = language.Tracker(ALL, "English", detect=True)
        for text in ("Hello?", "हॅलो", "ok"):
            track.hear(text)
        self.assertEqual(track.hear("मुझे फीस के बारे में बताइए"), "English")  # detection is over; one turn is no row
        self.assertEqual(track.notes, ["Language unsure (too short); kept English"])


class Recording(providers.FakeSpeech):
    """FakeSpeech that remembers which language each agent line was spoken in."""
    def __init__(self):
        self.spoken = []

    def speak(self, text, language):
        self.spoken.append((text, language))
        return super().speak(text, language)


class Identifying(Recording):
    """A speech adapter with language identification: `heard` maps a turn's text to the provider's language."""
    def __init__(self, heard):
        super().__init__()
        self.heard, self.asked, self.fixed = heard, [], []

    def transcribe(self, audio, language):
        self.fixed.append(language)
        return audio.decode()

    def detect_language(self, audio):
        self.asked.append(audio)
        return audio.decode(), self.heard.get(audio.decode())


class Calls(Base):
    def setUp(self):
        super().setUp()
        self.speech = Recording()
        self.engine = self.build(VOICE_ENGINE_INBOUND_PROFILE="assistant@draft")

    def inbound(self, script, provider="u-1"):
        self.media.script = script
        self.engine.inbound(provider, NUMBER)
        self.run_jobs()
        data = self.events()[-1]["data"]
        return data, self.engine.store.call(data["call_id"])

    def answers(self):
        """(text, language) of every agent line after the opening."""
        return self.speech.spoken[2:]

    def test_inbound_opens_in_two_languages_then_answers_in_hindi(self):
        greetings = PROFILE["assistant@draft"]["greetings"]
        data, call = self.inbound(["मुझे फीस के बारे में बताइए", "अलविदा"])
        self.assertEqual(self.speech.spoken[:2], [(greetings["English"], "English"), (greetings["Marathi"], "Marathi")])
        self.assertEqual(self.answers(), [(FEE, "Hindi"), (agent.FAREWELL["Hindi"], "Hindi")])
        self.assertEqual((data["language"], call["language"], call["reason"]), ("Hindi", "Hindi", None))

    def test_inbound_marathi_and_latin_script_hinglish(self):
        data, _ = self.inbound(["फीसबद्दल माहिती सांगा", "धन्यवाद, बाय"])
        self.assertEqual(self.answers(), [(FEE, "Marathi"), (agent.FAREWELL["Marathi"], "Marathi")])
        self.assertEqual(data["language"], "Marathi")
        self.speech.spoken.clear()
        data, _ = self.inbound(["fees kitni hai batao", "अलविदा"], provider="u-2")
        self.assertEqual(self.answers(), [(FEE, "Hindi"), (agent.FAREWELL["Hindi"], "Hindi")])
        self.assertEqual(data["language"], "Hindi")

    def test_a_short_or_mixed_first_turn_keeps_the_first_language_and_says_why(self):
        data, call = self.inbound(["हाँ", "मुझे फीस के बारे में बताइए", "अलविदा"])  # the second turn decides
        self.assertEqual((data["language"], call["reason"]), ("Hindi", None))
        self.assertEqual(self.answers(), [(self.profiles["assistant@draft"]["answer"], "English"), (FEE, "Hindi"),
                                          (agent.FAREWELL["Hindi"], "Hindi")])
        data, call = self.inbound(["हाँ", "Hello?", "admission fees बद्दल सांगा", "मुझे फीस के बारे में बताइए", "bye"],
                                  provider="u-2")
        self.assertEqual((data["language"], data["outcome"]), ("English", "Callback"))
        self.assertEqual(call["reason"], "Language unsure (mixed scripts); kept English")
        self.assertEqual(self.answers()[-1], (agent.FAREWELL["English"], "English"))

    def test_detection_only_picks_the_profiles_languages(self):
        profile = PROFILE["assistant@draft"] | {"languages": ["English", "Hindi"], "greetings": {}}
        (self.dir / "two.json").write_text(json.dumps({"assistant@draft": profile}, ensure_ascii=False))
        self.engine = self.build(VOICE_ENGINE_PROFILES=str(self.dir / "two.json"),
                                 VOICE_ENGINE_INBOUND_PROFILE="assistant@draft")
        data, call = self.inbound(["मला फीस किती आहे ते सांगा", "मला वेळ सांगा", "मला फी किती आहे", "bye"])
        self.assertEqual(self.speech.spoken[0], (profile["greeting"], "English"))  # no greetings: the one greeting
        self.assertEqual(data["language"], "English")
        self.assertEqual(call["reason"], "Language unsure (Marathi is not set up for this agent); kept English")

    def test_one_change_after_two_turns_in_a_row_and_never_back(self):
        data, call = self.inbound(["What are the fees for the course?", "मुझे फीस बताइए", "What are your hours?",
                                   "मुझे फीस के बारे में बताइए", "आपका समय क्या है", "What are your hours please?",
                                   "Tell me the fees please", "अलविदा"])
        self.assertEqual([spoken for _, spoken in self.answers()],
                         ["English", "English", "English", "English", "Hindi", "Hindi", "Hindi", "Hindi"])
        self.assertEqual(self.answers()[-1], (agent.FAREWELL["Hindi"], "Hindi"))
        self.assertEqual((data["language"], call["reason"]), ("Hindi", "Language changed from English to Hindi"))

    def test_outbound_keeps_the_intents_language_unless_two_turns_say_otherwise(self):
        self.call(script=["What are the fees?", "मला फीस सांगा", "Tell me your hours please", "धन्यवाद, बाय"],
                  language="Marathi")
        data = self.events()[-1]["data"]
        self.assertEqual(data["language"], "Marathi")
        self.assertEqual({spoken for _, spoken in self.speech.spoken}, {"Marathi"})  # greeting included
        self.speech.spoken.clear()
        self.call(script=["What are the fees?", "What are your hours?", "bye"], language="Marathi",
                  idempotency_key="k2")
        data = self.events()[-1]["data"]
        self.assertEqual([spoken for _, spoken in self.speech.spoken], ["Marathi", "Marathi", "English", "English"])
        self.assertEqual(data["language"], "English")
        self.assertEqual(self.engine.store.call(data["call_id"])["reason"], "Language changed from Marathi to English")

    def test_the_speech_providers_language_identification_is_used_on_every_turn(self):
        self.speech = Identifying({"mala fees sanga": "Marathi", "What are your hours?": "English"})
        self.engine = self.build(VOICE_ENGINE_INBOUND_PROFILE="assistant@draft")
        data, _ = self.inbound(["mala fees sanga", "What are your hours?", "बाय"])
        self.assertEqual(len(self.speech.asked), 3)
        self.assertEqual(self.answers(), [(FEE, "Marathi"), (HOURS, "Marathi"), (agent.FAREWELL["Marathi"], "Marathi")])
        self.assertEqual(data["language"], "Marathi")
        self.assertEqual(self.speech.fixed, [])

    def test_outbound_calls_transcribe_in_the_intents_language_not_the_providers_detection(self):
        self.speech = Identifying({"What are the fees?": "English", "What are your hours?": "English"})
        self.engine = self.build()
        self.call(script=["What are the fees?", "What are your hours?", "धन्यवाद, बाय"], language="Marathi")
        self.assertEqual((self.speech.asked, self.speech.fixed[:2]), ([], ["Marathi", "Marathi"]))

    def test_goodbye_words_of_every_language_end_the_call(self):
        profile = PROFILE["assistant@draft"] | {"escalation": {"keywords": [], "on_unanswered": True}}
        (self.dir / "strict.json").write_text(json.dumps({"assistant@draft": profile}, ensure_ascii=False))
        self.engine = self.build(VOICE_ENGINE_PROFILES=str(self.dir / "strict.json"),
                                 VOICE_ENGINE_INBOUND_PROFILE="assistant@draft")
        data, call = self.inbound(["mujhe fees batao please", "ok bye"])  # a Hindi call, an English goodbye
        self.assertEqual((data["language"], data["outcome"], call["reason"]), ("Hindi", "Callback", None))
        self.assertEqual(self.answers(), [(FEE, "Hindi"), (agent.FAREWELL["Hindi"], "Hindi")])

    def test_an_inbound_call_greets_in_the_first_language_too(self):
        profile = PROFILE["assistant@draft"] | {"greetings": {"Marathi": PROFILE["assistant@draft"]["greetings"]["Marathi"]}}
        (self.dir / "second.json").write_text(json.dumps({"assistant@draft": profile}, ensure_ascii=False))
        self.engine = self.build(VOICE_ENGINE_PROFILES=str(self.dir / "second.json"),
                                 VOICE_ENGINE_INBOUND_PROFILE="assistant@draft")
        self.inbound(["bye"])
        self.assertEqual(self.speech.spoken[:2], [(profile["greeting"], "English"),
                                                  (profile["greetings"]["Marathi"], "Marathi")])

    def test_greetings_must_be_for_the_profiles_languages(self):
        bad = PROFILE["assistant@draft"] | {"greetings": {"Tamil": "Vanakkam"}}
        (self.dir / "bad.json").write_text(json.dumps({"assistant@draft": bad}, ensure_ascii=False))
        with self.assertRaises(ValueError):
            config.load(self.env | {"VOICE_ENGINE_PROFILES": str(self.dir / "bad.json")})


class Sarvam(unittest.TestCase):
    def test_detect_language_asks_for_identification_and_maps_the_code(self):
        sent = []

        def handle(request):
            sent.append(request.read())
            return httpx.Response(200, json={"transcript": "मला फीस सांगा", "language_code": "mr-IN"})
        sarvam = real.Sarvam("fictional-key")
        sarvam.http = httpx.Client(transport=httpx.MockTransport(handle))
        self.assertEqual(sarvam.detect_language(b"RIFF"), ("मला फीस सांगा", "Marathi"))
        self.assertIn(b'name="language_code"\r\n\r\nunknown', sent[0])
        sarvam.http = httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"transcript": "vanakkam", "language_code": "ta-IN"})))
        self.assertEqual(sarvam.detect_language(b"RIFF"), ("vanakkam", None))
