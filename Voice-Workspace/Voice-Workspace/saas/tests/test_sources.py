import os
import secrets
import socket
import unittest
from unittest.mock import patch

import httpx

from tests.test_pilot import Base
import core
import sources

AGENT = {"name": "Second", "provider": "LiveKit", "model": "Gemini", "active": True, "greeting": "Hello",
         "answer": "A counsellor will confirm."}
COURSES = ("Sample Institute course catalog. Data Science course: next batch starts 5 January, fee 40000 rupees. "
           "Web Design course: weekend batch, fee 25000 rupees. डेटा सायन्स कोर्सची फीस ४०००० रुपये आहे.")


def resolver_for(*addresses):
    calls = []

    def resolve(host, port, type=0):
        calls.append(host)
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]
    resolve.calls = calls
    return resolve


class Sources(Base):
    def setUp(self):
        super().setUp()
        self.agent = self.client.get(self.url).json()["agents"][0]["id"]
        self.path = self.url + "/agents/" + self.agent + "/sources"

    def add(self, text=COURSES, title="catalog.txt", kind="file", client=None, path=None):
        return (client or self.client).post(path or self.path, json={"kind": kind, "title": title, "text": text},
                                            headers={"Idempotency-Key": secrets.token_hex(8)})

    def find(self, query, path=None):
        res = self.client.get((path or self.path) + "/search", params={"q": query})
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["results"]

    def test_add_list_search_delete(self):
        res = self.add()
        self.assertEqual(res.status_code, 200, res.text)
        ident = res.json()["id"]
        listed = self.client.get(self.path).json()
        self.assertEqual([s["title"] for s in listed["sources"]], ["catalog.txt"])
        self.assertFalse(listed["fetch_urls"])
        self.assertFalse(listed["drafting"])
        self.assertNotIn("body", listed["sources"][0])
        hit = self.find("When does the data science batch start?")
        self.assertEqual(hit[0]["source"], ident)
        self.assertIn("5 January", hit[0]["text"])
        self.assertLessEqual(len(hit[0]["text"]), 600)
        self.assertTrue(self.find("फीस किती"))  # Devanagari words are indexed and searched alike
        self.assertTrue(self.find("फ़ीस"))  # nukta folded like the practice matcher
        self.assertEqual(self.find("zebra"), [])
        with core.tx(False) as db:  # audit holds ids only, never the text or title
            target = db.execute("SELECT event,target FROM audit WHERE event='source.added'").fetchone()
            self.assertEqual(tuple(target), ("source.added", self.agent + "/" + ident))
        self.assertEqual(self.client.delete(self.path + "/" + ident).status_code, 200)
        self.assertEqual(self.find("data science"), [])
        with core.tx(False) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM source_chunks").fetchone()[0], 0)
        self.assertEqual(self.client.delete(self.path + "/" + ident).status_code, 404)

    def test_idempotent_add(self):
        body = {"kind": "text", "title": "Notes", "text": "Fees are listed."}
        first = self.client.post(self.path, json=body, headers={"Idempotency-Key": "k1"}).json()
        self.assertEqual(self.client.post(self.path, json=body, headers={"Idempotency-Key": "k1"}).json(), first)
        self.assertEqual(len(self.client.get(self.path).json()["sources"]), 1)

    def test_limits(self):
        big = "word " * (sources.MAX_BYTES // 5 + 10)
        self.assertEqual(self.add(big).status_code, 422)
        devanagari = "फीस " * (sources.MAX_BYTES // 8 + 10)  # under the character cap but over 200 KB in UTF-8
        self.assertEqual(self.add(devanagari).status_code, 422)
        self.assertEqual(self.add("ok " * 60000).status_code, 200)  # 180 KB passes the 64 KB API body limit here only
        self.assertEqual(self.client.post(self.url + "/tasks/x", content=b"x" * 70000,
                                          headers={"Content-Type": "application/json"}).status_code, 413)
        self.assertEqual(self.add("   ").status_code, 422)
        self.assertEqual(self.add("<script>only()</script>", "x.html").status_code, 422)  # no readable text
        self.assertEqual(self.client.post(self.path, json={"kind": "url", "title": "x", "text": "y"}).status_code, 422)
        for i in range(sources.MAX_SOURCES - 1):
            self.assertEqual(self.add(f"note {i}").status_code, 200)
        res = self.add("one too many")
        self.assertEqual(res.status_code, 409)
        self.assertIn("up to 20 sources", res.json()["detail"])

    def test_owner_only_and_isolation(self):
        self.add()
        staff, _ = self.staff()
        self.assertEqual(self.add("staff text", client=staff).status_code, 403)
        self.assertEqual(staff.get(self.path).status_code, 200)  # members can see and test search
        self.assertEqual(staff.get(self.path + "/search", params={"q": "fee"}).status_code, 200)
        ident = self.client.get(self.path).json()["sources"][0]["id"]
        self.assertEqual(staff.delete(self.path + "/" + ident).status_code, 403)
        self.assertEqual(staff.post(self.url + "/agents/" + self.agent + "/draft-from-sources").status_code, 403)
        # Another agent in the same workspace finds nothing from this agent's sources, and cannot delete them.
        second = self.client.post(self.url + "/agents", json=AGENT).json()["id"]
        other = self.url + "/agents/" + second + "/sources"
        self.assertEqual(self.find("data science", other), [])
        self.assertEqual(self.client.delete(other + "/" + ident).status_code, 404)
        # Another workspace: its agents cannot see or reach this one.
        space = self.create("Elsewhere")
        foreign = "/api/spaces/" + space + "/agents/" + self.agent + "/sources"
        self.assertEqual(self.client.get(foreign).status_code, 404)
        self.assertEqual(self.add(path=foreign).status_code, 404)
        code = self.client.post("/api/spaces/" + space + "/invitations", json={"email": "out@example.test"}).json()["code"]
        outsider = self.client_for()  # staff of the other workspace only
        self.signup(outsider, code, "out@example.test")
        self.assertEqual(outsider.get(self.path).status_code, 404)
        with core.tx(False) as db:
            self.assertEqual(sources.search(db, space, self.agent, "data science"), [])

    def test_html_is_stripped(self):
        page = ("<html><head><title>T</title><style>.x{color:red}</style></head><body><h1>Fees</h1>"
                "<p>Course fee is 40000 &amp; up.</p><script>alert('steal')</script><p>Batch &lt;soon&gt;</p></body></html>")
        self.assertEqual(self.add(page, "fees.html").status_code, 200)
        with core.tx(False) as db:
            body = db.execute("SELECT body FROM knowledge_sources").fetchone()[0]
        self.assertEqual(body, "Fees\nCourse fee is 40000 & up.\nBatch <soon>")
        self.assertEqual(sources.clean(sources.html_text("<p>a</p><svg><text>hidden</text></svg><div>b</div>")), "a\nb")

    def test_hostile_queries_are_plain_words(self):
        self.add('He said "AND" then NEAR(x y) and fee* OR - ^ : { }')
        for query in ['"', '""', 'fee"', 'AND', 'OR NOT', 'NEAR(fee, 5)', '*', 'fee*', 'col:fee', '(', ')', '^fee',
                      '{a b}', "'; DROP TABLE knowledge_sources; --", "-fee", "\x00", "a" * 300]:
            res = self.client.get(self.path + "/search", params={"q": query})
            self.assertEqual(res.status_code, 200, query)
        self.assertTrue(self.find("NEAR"))  # operator words are matched as words
        self.assertTrue(self.find('fee* "AND'))
        self.assertEqual(sources.match_query('a" OR b* NEAR(c)'), '"a" OR "or" OR "b" OR "near" OR "c"')
        self.assertEqual(self.client.get(self.path + "/search", params={"q": "a" * 301}).status_code, 422)

    def test_chunks_overlap_and_cover_text(self):
        body = " ".join(f"w{i:04d}" for i in range(600))  # 3,599 characters
        parts = sources.chunks(body)
        self.assertTrue(all(len(p) <= sources.CHUNK for p in parts))
        self.assertGreater(len(parts), 7)
        for a, b in zip(parts, parts[1:]):
            self.assertEqual(a.split()[-1] in b.split(), True)  # overlap: the last word repeats in the next chunk
        self.assertEqual(set(" ".join(parts).split()), set(body.split()))
        self.assertEqual(sources.chunks("x" * 1200)[0], "x" * 500)  # no whitespace still cuts
        self.assertEqual(sources.chunks(""), [])


class FakeWeb:
    """An httpx transport answering by URL. Records what was requested; never touches the network."""

    def __init__(self, routes):
        self.routes, self.seen = routes, []

    def __call__(self, request):
        self.seen.append((str(request.url), request.headers.get("host"), request.extensions.get("sni_hostname")))
        self.encoding = request.headers.get("accept-encoding")
        status, headers, body = self.routes[str(request.url)]
        return httpx.Response(status, headers=headers, content=body)


class Pages(Base):
    def setUp(self):
        super().setUp()
        self.agent = self.client.get(self.url).json()["agents"][0]["id"]
        self.path = self.url + "/agents/" + self.agent + "/sources/url"

    def fetch(self, url, routes, resolve):
        web = FakeWeb(routes)
        with patch.dict(os.environ, {"VOICE_FETCH_URLS": "1"}), patch.object(sources, "resolver", resolve), \
                patch.object(sources, "transport", httpx.MockTransport(web)):
            res = self.client.post(self.path, json={"url": url}, headers={"Idempotency-Key": secrets.token_hex(8)})
        return res, web

    def test_off_by_default(self):
        res = self.client.post(self.path, json={"url": "https://example.test/"})
        self.assertEqual(res.status_code, 403)
        self.assertFalse(self.client.get(self.url + "/agents/" + self.agent + "/sources").json()["fetch_urls"])

    def test_fetches_pinned_to_the_checked_address(self):
        html = b"<html><body><p>Admissions open. Fee 40000.</p></body></html>"
        res, web = self.fetch("https://college.example.test/courses?x=1",
                              {"https://93.184.215.14/courses?x=1": (200, {"content-type": "text/html; charset=utf-8"}, html)},
                              resolver_for("93.184.215.14"))
        self.assertEqual(res.status_code, 200, res.text)
        # Connected to the address that was checked, with the real name for Host and the certificate (SNI).
        self.assertEqual(web.seen, [("https://93.184.215.14/courses?x=1", "college.example.test", "college.example.test")])
        listed = self.client.get(self.url + "/agents/" + self.agent + "/sources").json()["sources"]
        self.assertEqual((listed[0]["kind"], listed[0]["title"]), ("url", "college.example.test/courses"))
        with core.tx(False) as db:
            self.assertEqual(db.execute("SELECT body FROM knowledge_sources").fetchone()[0], "Admissions open. Fee 40000.")

    def test_rebinding_cannot_swap_the_address(self):
        """A resolver that answers public first and private afterwards: only one lookup, and the request goes to it."""
        answers = iter([["93.184.215.14"], ["127.0.0.1"], ["127.0.0.1"]])
        calls = []

        def resolve(host, port, type=0):
            calls.append(host)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in next(answers)]
        res, web = self.fetch("https://rebind.example.test/", {"https://93.184.215.14/": (200, {"content-type": "text/plain"}, b"Hi")},
                              resolve)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(len(calls), 1)
        self.assertEqual([s[0] for s in web.seen], ["https://93.184.215.14/"])

    def test_refusals(self):
        page = {"https://93.184.215.14/": (200, {"content-type": "text/html"}, b"ok")}
        for url, address in [("http://example.test/", "93.184.215.14"),  # not https
                             ("https://user:pw@example.test/", "93.184.215.14"),  # userinfo
                             ("https://example.test:8443/", "93.184.215.14"),  # port
                             ("https://example.test:99999/", "93.184.215.14"),  # bad port
                             ("https://internal.example.test/", "10.0.0.5"),
                             ("https://internal.example.test/", "192.168.1.1"),
                             ("https://internal.example.test/", "172.16.0.1"),
                             ("https://internal.example.test/", "127.0.0.1"),
                             ("https://internal.example.test/", "169.254.169.254"),  # cloud metadata
                             ("https://internal.example.test/", "100.64.0.1"),  # CGNAT
                             ("https://internal.example.test/", "0.0.0.0"),
                             ("https://internal.example.test/", "224.0.0.1"),  # multicast
                             ("https://internal.example.test/", "240.0.0.1"),  # reserved
                             ("https://internal.example.test/", "::1"),  # IPv6 loopback
                             ("https://internal.example.test/", "fe80::1"),  # IPv6 link-local
                             ("https://internal.example.test/", "fd00::1"),  # IPv6 unique local
                             ("https://internal.example.test/", "fec0::1"),  # IPv6 site-local (deprecated)
                             ("https://internal.example.test/", "::ffff:127.0.0.1"),  # IPv4-mapped loopback
                             ("https://internal.example.test/", "2002:7f00:1::"),  # 6to4 around 127.0.0.1
                             ("https://[::1]/", "93.184.215.14"),  # literal IPv6 loopback
                             ("https://127.0.0.1/", "93.184.215.14")]:  # literal loopback
            res, web = self.fetch(url, page, resolver_for(address))
            self.assertEqual(res.status_code, 422, (url, address))
            self.assertEqual(web.seen, [], (url, address))  # refused before any request
        # Every resolved address is checked, not just the first.
        res, web = self.fetch("https://mixed.example.test/", page, resolver_for("93.184.215.14", "10.0.0.1"))
        self.assertEqual((res.status_code, web.seen), (422, []))

        def missing(host, port, type=0):
            raise socket.gaierror("no such host")
        self.assertEqual(self.fetch("https://missing.example.test/", page, missing)[0].status_code, 422)

    def test_redirects_are_checked_each_hop(self):
        public = resolver_for("93.184.215.14")
        routes = {"https://93.184.215.14/a": (302, {"location": "https://127.0.0.1/admin"}, b"")}
        res, web = self.fetch("https://college.example.test/a", routes, public)
        self.assertEqual(res.status_code, 422)
        self.assertEqual(len(web.seen), 1)  # never followed to the private address
        routes = {"https://93.184.215.14/a": (301, {"location": "http://college.example.test/b"}, b"")}
        self.assertEqual(self.fetch("https://college.example.test/a", routes, public)[0].status_code, 422)
        loop = {"https://93.184.215.14/a": (302, {"location": "/a"}, b"")}
        res, web = self.fetch("https://college.example.test/a", loop, public)
        self.assertEqual((res.status_code, len(web.seen)), (422, sources.MAX_HOPS + 1))
        ok = {"https://93.184.215.14/a": (302, {"location": "/b"}, b""),
              "https://93.184.215.14/b": (200, {"content-type": "text/plain"}, b"Final page")}
        self.assertEqual(self.fetch("https://college.example.test/a", ok, public)[0].status_code, 200)

    def test_size_type_and_status_caps(self):
        public = resolver_for("93.184.215.14")
        for status, headers, body in [(200, {"content-type": "application/pdf"}, b"%PDF"),
                                      (200, {"content-type": "image/png"}, b"x"),
                                      (200, {}, b"no type"),
                                      (404, {"content-type": "text/html"}, b"gone"),
                                      (200, {"content-type": "text/plain"}, b"a" * (sources.PAGE_BYTES + 1))]:
            res, _ = self.fetch("https://college.example.test/", {"https://93.184.215.14/": (status, headers, body)}, public)
            self.assertEqual(res.status_code, 422, (status, headers))

    def test_no_compression(self):
        """Identity only, so a small compressed body cannot inflate past the 2 MB check while it is read."""
        public = resolver_for("93.184.215.14")
        res, web = self.fetch("https://college.example.test/", {"https://93.184.215.14/": (200, {"content-type": "text/plain"}, b"ok")}, public)
        self.assertEqual((res.status_code, web.encoding), (200, "identity"))
        res, _ = self.fetch("https://college.example.test/", {"https://93.184.215.14/": (
            200, {"content-type": "text/plain", "content-encoding": "gzip"}, __import__("gzip").compress(b"a" * 1000))}, public)
        self.assertEqual(res.status_code, 422)

    def test_unsendable_addresses_are_plain_422(self):
        public = resolver_for("93.184.215.14")
        for url in ["https://bücher.example.test/", "https://college.example.test/\x00"]:
            res, web = self.fetch(url, {}, public)
            self.assertEqual((res.status_code, res.json()["detail"], web.seen), (422, "Enter a valid web address", []), url)

    def test_network_failure_is_a_plain_message(self):
        def broken(request):
            raise httpx.ConnectError("refused")
        with patch.dict(os.environ, {"VOICE_FETCH_URLS": "1"}), patch.object(sources, "resolver", resolver_for("93.184.215.14")), \
                patch.object(sources, "transport", httpx.MockTransport(broken)):
            res = self.client.post(self.path, json={"url": "https://college.example.test/"})
        self.assertEqual((res.status_code, res.json()["detail"]), (422, "That page could not be loaded"))

    def test_staff_cannot_fetch(self):
        staff, _ = self.staff()
        with patch.dict(os.environ, {"VOICE_FETCH_URLS": "1"}):
            self.assertEqual(staff.post(self.path, json={"url": "https://example.test/"}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
