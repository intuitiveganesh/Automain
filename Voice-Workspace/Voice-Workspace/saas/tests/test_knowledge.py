import json
import unittest

from tests.test_pilot import Base
import core
import knowledge

FEES = {"id": "a1", "question": "What are the fees?", "answer": "Fees are ₹2,000 a month.", "keywords": ["fee", "फीस"]}
HOURS = {"id": "b2", "question": "When are you open?", "answer": "9 am to 5 pm on weekdays.", "keywords": ["hours", "open", "वेळ"]}
CONFIG = {"answer": "The team will confirm.", "knowledge": [FEES, HOURS],
          "escalation": {"keywords": ["complaint", "तक्रार"], "on_unanswered": False}}


class Matching(unittest.TestCase):
    def test_english_whole_words(self):
        self.assertIs(knowledge.match(CONFIG, "What is the FEE for maths?"), FEES)
        self.assertIsNone(knowledge.match(CONFIG, "I feel unwell"))  # no partial Latin words
        self.assertIs(knowledge.match(CONFIG, "Are you open on Saturday?"), HOURS)

    def test_hindi_and_marathi(self):
        self.assertIs(knowledge.match(CONFIG, "फीस कितनी है?"), FEES)
        self.assertIs(knowledge.match(CONFIG, "मला फीसबद्दल माहिती हवी"), FEES)  # Marathi suffix
        self.assertIs(knowledge.match(CONFIG, "वेळ काय आहे।"), HOURS)  # danda ends the word

    def test_suffix_does_not_cross_virama_nukta_or_digits(self):
        rate = {"knowledge": [{"id": "r", "question": "Rate?", "answer": "x", "keywords": ["दर"]}]}
        self.assertIsNone(knowledge.match(rate, "मुझे सिर में दर्द है"))  # दर्द (pain) is not दर (rate)
        self.assertIs(knowledge.match(rate, "दराबद्दल सांगा"), rate["knowledge"][0])  # vowel-sign suffix still matches
        stop = {"escalation": {"keywords": ["बस"], "on_unanswered": False}}
        self.assertIsNone(knowledge.escalate(stop, "मैं बस्ती से हूँ", None))
        self.assertIsNone(knowledge.match({"knowledge": [{"id": "n", "question": "q", "answer": "a", "keywords": ["१०"]}]}, "१००० रुपये"))
        self.assertEqual(knowledge.escalate(CONFIG, "मला तक्रारी करायच्या आहेत", None), "Caller said “तक्रार”")

    def test_nukta_and_zero_width_spellings_match(self):
        with_nukta = {"knowledge": [{"id": "f", "question": "q", "answer": "a", "keywords": ["फ़ीस"]}]}
        self.assertIs(knowledge.match(with_nukta, "फीस कितनी है"), with_nukta["knowledge"][0])
        self.assertIs(knowledge.match(CONFIG, "फ़ीस कितनी है"), FEES)  # keyword फीस, caller typed फ़ीस
        self.assertIs(knowledge.match(CONFIG, "\u092b\u093c\u0940\u0938 बताइए"), FEES)  # decomposed nukta
        zwj = {"knowledge": [{"id": "z", "question": "q", "answer": "a", "keywords": ["कऱ्या"]}]}
        self.assertIs(knowledge.match(zwj, "कर्\u200dया"), zwj["knowledge"][0])  # Marathi ऱ्या typed as र्‍या
        joined = {"knowledge": [{"id": "j", "question": "q", "answer": "a", "keywords": ["र्या"]}]}
        self.assertIs(knowledge.match(joined, "र्\u200dया"), joined["knowledge"][0])  # ZWJ ignored

    def test_tie_break_and_question_text(self):
        both = "fee hours"
        self.assertIs(knowledge.match(CONFIG, both), FEES)  # one hit each, first in list
        self.assertIs(knowledge.match(CONFIG, "hours and when are you open"), HOURS)  # more hits wins
        only_question = {"knowledge": [dict(FEES, keywords=[])]}
        self.assertIs(knowledge.match(only_question, "so what are the fees?"), only_question["knowledge"][0])

    def test_escalation(self):
        self.assertEqual(knowledge.escalate(CONFIG, "fee complaint", FEES), "Caller said “complaint”")
        self.assertEqual(knowledge.escalate(CONFIG, "मला तक्रार करायची आहे", None), "Caller said “तक्रार”")
        self.assertIsNone(knowledge.escalate(CONFIG, "anything else", None))
        rules = dict(CONFIG, escalation={"keywords": [], "on_unanswered": True})
        self.assertEqual(knowledge.escalate(rules, "anything else", None), "No approved answer matched")
        self.assertIsNone(knowledge.escalate(rules, "fee", FEES))

    def test_old_config_without_fields(self):
        old = {"answer": "x", "greeting": "y"}
        self.assertIsNone(knowledge.match(old, "fee"))
        self.assertIsNone(knowledge.escalate(old, "fee", None))


class Calls(Base):
    def setUp(self):
        super().setUp()
        s = self.client.get(self.url).json()
        self.agent = s["agents"][0]
        lead = dict(name="Sample", reference="k-1", voice=True, whatsapp=False, evidence="Practice form")
        self.lead = self.client.post(self.url + "/leads", json=lead).json()["id"]

    def save(self, client=None, status=200, **change):
        body = {k: self.agent[k] for k in ("name", "provider", "model", "active", "greeting", "answer")}
        body |= {"version": self.agent["version"], "knowledge": [dict(FEES, id="")],
                 "escalation": {"keywords": ["complaint"], "on_unanswered": True}} | change
        r = (client or self.client).put(self.url + "/agents/" + self.agent["id"], json=body)
        self.assertEqual(r.status_code, status, r.text)
        self.agent = next(a for a in self.client.get(self.url).json()["agents"] if a["id"] == self.agent["id"])

    def call(self, key, status=200, **kw):
        body = dict(agent=self.agent["id"], lead=self.lead, language="English", outcome="Answered") | kw
        r = self.client.post(self.url + "/calls", json=body, headers={"Idempotency-Key": key})
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def detail(self, ident):
        return self.client.get(self.url + "/calls/" + ident).json()

    def test_matched_answer_and_insight(self):
        self.save()
        self.assertRegex(self.agent["knowledge"][0]["id"], r"^[0-9a-f]{24}$")
        d = self.detail(self.call("a", question="How much is the fee?")["id"])
        self.assertEqual(d["transcript"][1:], ["How much is the fee?", FEES["answer"]])
        self.assertEqual((d["outcome"], d["insight"]), ("Answered", {"matched": FEES["question"], "reason": None}))

    def test_escalation_creates_task(self):
        self.save()
        for key, words, reason in (("a", "I have a complaint about the fee", "Caller said “complaint”"),
                                   ("b", "Do you teach chess?", "No approved answer matched")):
            d = self.detail(self.call(key, question=words)["id"])
            self.assertEqual((d["outcome"], d["insight"]["reason"]), ("Escalated", reason))
        tasks = self.client.get(self.url).json()["tasks"]
        self.assertEqual([t["note"] for t in tasks], ["Human handoff", "Human handoff"])

    def test_without_question_unchanged(self):
        self.save()
        d = self.detail(self.call("a", outcome="Callback")["id"])
        self.assertEqual(d["transcript"][1:], ["Please call me later.", "Our team will follow up."])
        self.assertIsNone(d["insight"])

    def test_old_agent_config_still_works(self):
        with core.tx() as db:
            config = json.loads(db.execute("SELECT config FROM agents WHERE id=?", (self.agent["id"],)).fetchone()[0])
            for k in ("knowledge", "escalation"):
                config.pop(k, None)
            db.execute("UPDATE agents SET config=? WHERE id=?", (json.dumps(config), self.agent["id"]))
        d = self.detail(self.call("a", question="fee?")["id"])
        self.assertEqual(d["transcript"][2], self.agent["answer"])
        self.assertEqual(d["insight"], {"matched": None, "reason": None})
        self.save()  # edits fine and adds the new fields
        self.assertEqual(len(self.agent["knowledge"]), 1)

    def test_limits_and_owner_only(self):
        self.save(status=422, knowledge=[dict(FEES, id="")] * 51)
        self.save(status=422, knowledge=[dict(FEES, id="", answer="x" * 801)])
        self.save(status=422, knowledge=[dict(FEES, id="", keywords=["k"] * 11)])
        self.save(status=422, escalation={"keywords": ["x" * 41], "on_unanswered": False})
        self.call("a", status=422, question="x" * 301)
        code = self.client.post(self.url + "/invitations", json={"email": "staff@example.test"}).json()["code"]
        staff = self.client_for()
        self.signup(staff, code, "staff@example.test")
        self.save(client=staff, status=403)

    def test_snapshot_kept_after_edit(self):
        self.save()
        first = self.call("a", question="fee")["id"]
        self.save(knowledge=[])
        self.assertEqual(self.detail(first)["snapshot"]["knowledge"][0]["question"], FEES["question"])
        d = self.detail(self.call("b", question="fee")["id"])
        self.assertEqual(d["outcome"], "Escalated")  # no answers left, on_unanswered escalates

    def test_replay(self):
        self.save()
        first = self.call("same", question="fee")
        self.assertEqual(self.call("same", question="fee"), first)
        self.call("same", status=409, question="hours")
        self.assertEqual(len(self.client.get(self.url).json()["calls"]), 1)

    def test_other_workspace_cannot_read_insight(self):
        self.save()
        ident = self.call("a", question="fee")["id"]
        other = self.client_for()
        code = self.client.post(self.url + "/invitations", json={"email": "o@example.test"}).json()["code"]
        self.signup(other, code, "o@example.test")
        mine = other.post("/api/spaces", json={"name": "Mine", "plan": "Reception"}).json()["id"]
        self.assertEqual(other.get("/api/spaces/" + mine + "/calls/" + ident).status_code, 404)
        self.assertEqual(self.client_for().get(self.url + "/calls/" + ident).status_code, 401)

    def test_hand_over_reply_in_callers_language(self):
        self.save()
        replies = {}
        for key, language in (("h", "Hindi"), ("m", "Marathi"), ("e", "English"), ("t", "Tamil")):
            if language == "Tamil":
                sol = self.client.get(self.url).json()["solution"]
                self.client.put(self.url + "/solution", json={"languages": sol["languages"] + ["Tamil"],
                                "outcomes": sol["outcomes"], "version": sol["version"]})
            d = self.detail(self.call(key, question="complaint", language=language)["id"])
            replies[language] = d["transcript"][2]
        self.assertEqual(replies["Hindi"], "हमारी टीम का एक सदस्य जल्द ही आपको वापस कॉल करेगा।")
        self.assertEqual(replies["Marathi"], "आमच्या टीममधील एक सदस्य लवकरच तुम्हाला परत कॉल करेल.")
        self.assertEqual(replies["English"], "A member of our team will call you back soon.")
        self.assertEqual(replies["Tamil"], replies["English"])  # languages without a line fall back to English
