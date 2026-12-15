"""Knowledge sources and search (W2): an agent's own material, split into chunks and indexed with SQLite FTS5.

Owners add pasted text, files the browser reads as text (.txt, .md, .csv, .html) and, when the operator turns it
on, web pages. Search is deterministic full-text ranking (bm25). Source text is never logged or audited.
"""
import ipaddress
import os
import re
import socket
import time
from html.parser import HTMLParser
from typing import Annotated, Literal
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import StringConstraints

import knowledge
from core import PREFIX, Input, Text, audit, member, now, once, record, require, rows, tx, uid


def drafter_on():
    import drafter  # here, not at the top: drafter imports business, which imports sources through cp_tools
    return drafter.settings() is not None

router = APIRouter()
MAX_BYTES = 200 * 1024  # text per source, UTF-8
MAX_SOURCES = 20  # per agent
CHUNK, OVERLAP = 500, 100  # characters
PAGE_BYTES = 2 * 1024 * 1024  # a fetched page before it is turned into text
FETCH_SECONDS = 8
MAX_HOPS = 3  # redirects, each one checked like the first address
CGNAT = ipaddress.ip_network("100.64.0.0/10")
SKIP = {"script", "style", "noscript", "template", "svg", "head"}
BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table", "ul", "ol"}
# Tests replace these two so no test touches the network.
resolver = socket.getaddrinfo
transport = None


class Document(Input):
    kind: Literal["text", "file"]
    title: Text
    text: Annotated[str, StringConstraints(min_length=1, max_length=MAX_BYTES)]


class Page(Input):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    title: Text | None = None


class Strip(HTMLParser):
    """Visible text of an HTML page: no tags, scripts or styles; block elements end a line."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        self.hidden += tag in SKIP
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP and self.hidden:
            self.hidden -= 1
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def html_text(markup):
    parser = Strip()
    parser.feed(markup)
    parser.close()
    return "".join(parser.parts)


def clean(text):
    """One space between words, one line per non-empty line."""
    return "\n".join(line for line in (" ".join(raw.split()) for raw in text.splitlines()) if line)


def looks_html(title, text):
    return title.lower().endswith((".html", ".htm")) or text.lstrip()[:1] == "<"


def chunks(body):
    """About CHUNK characters each, cut at whitespace, with OVERLAP characters repeated so no sentence is lost."""
    out, start = [], 0
    while start < len(body):
        end = min(len(body), start + CHUNK)
        if end < len(body):
            cut = max(body.rfind(" ", start + CHUNK // 2, end), body.rfind("\n", start + CHUNK // 2, end))
            end = cut if cut > start else end
        out.append(body[start:end].strip())
        if end >= len(body):
            break
        start = max(end - OVERLAP, start + 1)
        space = max(body.find(" ", start, end), body.find("\n", start, end))
        start = space + 1 if space != -1 else start
    return [c for c in out if c]


def match_query(text):
    """An FTS5 query from the caller's words only: each word quoted, any of them may match. Operators, quotes,
    stars and brackets in the input never reach FTS5 as syntax, because words() keeps letters and digits only."""
    terms = list(dict.fromkeys(knowledge.words(text)))[:12]
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)


def search(db, space, agent, query, limit=3):
    match = match_query(query or "")
    if not match:
        return []
    found = rows(db, """SELECT source_chunks.source source,s.title title,source_chunks.text text FROM source_chunks
                        JOIN knowledge_sources s ON s.space=source_chunks.space AND s.id=source_chunks.source
                        WHERE source_chunks MATCH ? AND source_chunks.space=? AND source_chunks.agent=?
                        ORDER BY bm25(source_chunks) LIMIT ?""", match, space, agent, max(1, min(int(limit), 10)))
    return [dict(r, text=r["text"][:600]) for r in found]


def add(db, space, agent, actor, kind, title, text):
    body = clean(html_text(text) if kind != "url" and looks_html(title, text) else text)
    require(body, "No readable text in that source", 422)
    require(len(body.encode()) <= MAX_BYTES, "A source can hold up to 200 KB of text. Split it into parts.", 422)
    count = db.execute("SELECT COUNT(*) FROM knowledge_sources WHERE space=? AND agent=?", (space, agent)).fetchone()[0]
    require(count < MAX_SOURCES, f"An agent can have up to {MAX_SOURCES} sources. Delete one first.", 409)
    ident = uid()
    db.execute("INSERT INTO knowledge_sources VALUES(?,?,?,?,?,?,?,?,?)",
               (space, ident, agent, kind, title, body, len(body), actor, now()))
    db.executemany("INSERT INTO source_chunks(words,text,space,agent,source) VALUES(?,?,?,?,?)",
                   [(" ".join(knowledge.words(c)), c, space, agent, ident) for c in chunks(body)])
    audit(db, space, actor, "source.added", agent + "/" + ident)
    return {"id": ident, "chars": len(body)}


# --- Web pages. Off unless VOICE_FETCH_URLS=1. ---

def fetching():
    return os.getenv("VOICE_FETCH_URLS") == "1"


def public(text):
    """True only for a globally routable unicast address. Embedded IPv4 (mapped, 6to4, Teredo) is checked too."""
    try:
        addr = ipaddress.ip_address(text.split("%")[0])
    except ValueError:
        return False
    if addr.version == 6:
        inner = addr.ipv4_mapped or addr.sixtofour or (addr.teredo and addr.teredo[1])
        if inner:
            return public(str(inner))
    return (addr.is_global and not (addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast
            or addr.is_reserved or addr.is_unspecified or getattr(addr, "is_site_local", False)) and (addr.version == 6 or addr not in CGNAT))


def refuse(message):
    raise HTTPException(422, message)


def checked(url):
    """(host, address) for an https address on port 443 whose host resolves only to public addresses."""
    try:
        part = urlsplit(url)
        port = part.port
    except ValueError:
        refuse("Enter a valid web address")
    if part.scheme != "https" or not part.hostname:
        refuse("Use an https:// web address")
    if part.username is not None or part.password is not None or port not in (None, 443):
        refuse("Use a plain https:// address without a user name or port")
    host = part.hostname
    try:
        found = [host] if _literal(host) else [info[4][0] for info in resolver(host, 443, type=socket.SOCK_STREAM)]
    except (OSError, UnicodeError):
        refuse("That web address could not be found")
    if not found or not all(public(a) for a in found):
        refuse("That address points to a private or reserved network")
    return host, found[0].split("%")[0]


def _literal(host):
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def fetch(url):
    """The page's text. Each hop connects to the address that was checked, so DNS rebinding cannot swap it."""
    deadline = time.monotonic() + FETCH_SECONDS
    try:
        with httpx.Client(transport=transport, timeout=FETCH_SECONDS, follow_redirects=False, trust_env=False) as client:
            for _ in range(MAX_HOPS + 1):
                host, address = checked(url)
                part = urlsplit(url)
                pinned = "https://" + (f"[{address}]" if ":" in address else address) + (part.path or "/") + (
                    "?" + part.query if part.query else "")
                extensions = {} if _literal(host) else {"sni_hostname": host}  # the certificate must match the name
                with client.stream("GET", pinned, headers={"Host": host, "Accept": "text/html, text/plain",
                                                              "Accept-Encoding": "identity"},  # no compression bomb
                                   extensions=extensions) as res:
                    if res.is_redirect:
                        url = urljoin(url, res.headers.get("location", ""))
                        continue
                    if res.status_code != 200:
                        refuse(f"The page did not load (status {res.status_code})")
                    if res.headers.get("content-encoding", "identity").strip().lower() not in ("", "identity"):
                        refuse("That page was sent compressed, which is not supported")
                    kind = res.headers.get("content-type", "").split(";")[0].strip().lower()
                    if kind not in ("text/html", "text/plain"):
                        refuse("Only web pages and plain text can be added")
                    data = bytearray()
                    for piece in res.iter_bytes():
                        data += piece
                        if len(data) > PAGE_BYTES:
                            refuse("That page is larger than 2 MB")
                        if time.monotonic() > deadline:
                            refuse("That page took too long to load")
                    text = data.decode(res.encoding or "utf-8", errors="replace")
                    return html_text(text) if kind == "text/html" else text
            refuse("That address redirects too many times")
    except httpx.HTTPError:
        refuse("That page could not be loaded")
    except (httpx.InvalidURL, UnicodeError, ValueError):  # a name or path httpx cannot send, e.g. an IDN Host header
        refuse("Enter a valid web address")


# --- Endpoints ---

@router.get(PREFIX + "/agents/{agent}/sources")
def list_sources(request: Request, space: str, agent: str):
    with tx(False) as db:
        member(db, request, space)
        record(db, "agents", space, agent)
        return {"sources": rows(db, """SELECT id,kind,title,chars,created FROM knowledge_sources
                                     WHERE space=? AND agent=? ORDER BY created,rowid""", space, agent),
                "limit": MAX_SOURCES, "fetch_urls": fetching(), "drafting": drafter_on()}


@router.post(PREFIX + "/agents/{agent}/sources")
def add_document(request: Request, space: str, agent: str, data: Document):
    with tx() as db:
        user = member(db, request, space, True)
        record(db, "agents", space, agent)
        return once(db, request, space, user["id"], "source.add/" + agent, data.model_dump(),
                    lambda: add(db, space, agent, user["id"], data.kind, data.title, data.text))


@router.post(PREFIX + "/agents/{agent}/sources/url")
def add_page(request: Request, space: str, agent: str, data: Page):
    require(fetching(), "Adding web pages is not turned on for this server", 403)
    with tx(False) as db:
        member(db, request, space, True)
        record(db, "agents", space, agent)
    text = fetch(data.url)
    title = data.title or (urlsplit(data.url).hostname + urlsplit(data.url).path)[:100]
    with tx() as db:
        user = member(db, request, space, True)
        record(db, "agents", space, agent)
        return once(db, request, space, user["id"], "source.url/" + agent, data.model_dump(),
                    lambda: add(db, space, agent, user["id"], "url", title, text))


@router.delete(PREFIX + "/agents/{agent}/sources/{source}")
def delete_source(request: Request, space: str, agent: str, source: str):
    with tx() as db:
        user = member(db, request, space, True)
        require(record(db, "knowledge_sources", space, source)["agent"] == agent)
        db.execute("DELETE FROM source_chunks WHERE space=? AND source=?", (space, source))
        db.execute("DELETE FROM knowledge_sources WHERE space=? AND id=?", (space, source))
        audit(db, space, user["id"], "source.deleted", agent + "/" + source)
        return {"deleted": source}


@router.get(PREFIX + "/agents/{agent}/sources/search")
def search_sources(request: Request, space: str, agent: str, q: str = ""):
    require(len(q) <= 300, "Search for up to 300 characters", 422)
    with tx(False) as db:
        member(db, request, space)
        record(db, "agents", space, agent)
        return {"results": search(db, space, agent, q)}
