"""Uprzejmy crawler: robots.txt, mapy witryny, limit tempa, wyciąganie głównej treści."""
from __future__ import annotations

import hashlib
import json
import logging
import time
import xml.etree.ElementTree as ET
from collections import deque
from datetime import datetime, timezone
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
import trafilatura
from lxml import html as lxml_html

from . import db
from .config import MIN_TEXT_CHARS, REQUEST_DELAY_S, USER_AGENT, Source

log = logging.getLogger(__name__)

SITEMAP_CANDIDATES = ["sitemap.xml", "sitemap_index.xml", "wp-sitemap.xml", "post-sitemap.xml", "page-sitemap.xml"]
MAX_SITEMAPS = 40


class Fetcher:
    def __init__(self, delay: float = REQUEST_DELAY_S):
        self.http = requests.Session()
        self.http.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "pl,en;q=0.8,fr;q=0.6"})
        self.delay = delay
        self._last = 0.0

    def get(self, url: str) -> requests.Response | None:
        wait = self.delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        try:
            r = self.http.get(url, timeout=20)
        except requests.RequestException as e:
            log.warning("Błąd pobierania %s: %s", url, e)
            return None
        if r.status_code == 429 or r.status_code >= 500:
            log.warning("HTTP %s dla %s - zwalniam", r.status_code, url)
            self.delay = min(self.delay * 2, 30)
            return None
        if r.status_code != 200:
            return None
        return r


def canonical(url: str) -> str:
    url, _ = urldefrag(url)
    p = urlparse(url)
    path = p.path or "/"
    query = f"?{p.query}" if p.query else ""
    return f"{p.scheme}://{p.netloc.lower()}{path}{query}"


def same_site(url: str, base: str) -> bool:
    a, b = urlparse(url).netloc.lower(), urlparse(base).netloc.lower()
    return a.removeprefix("www.") == b.removeprefix("www.")


def allowed(url: str, source: Source) -> bool:
    low = url.lower()
    if any(d in low for d in source.deny):
        return False
    if source.allow and not any(a in low for a in source.allow):
        return False
    return True


def load_robots(fetcher: Fetcher, source: Source) -> tuple[RobotFileParser, list[str]]:
    rp = RobotFileParser()
    robots_url = urljoin(source.base_url, "/robots.txt")
    r = fetcher.get(robots_url)
    lines = r.text.splitlines() if r is not None else []
    rp.parse(lines)
    sitemaps = [ln.split(":", 1)[1].strip() for ln in lines if ln.lower().startswith("sitemap:")]
    return rp, sitemaps


def parse_sitemap(xml_text: str) -> tuple[list[str], list[str]]:
    """Zwraca (adresy stron, adresy pod-map)."""
    try:
        root = ET.fromstring(xml_text.encode("utf-8", "ignore"))
    except ET.ParseError:
        return [], []
    tag = root.tag.split("}")[-1]
    locs = [el.text.strip() for el in root.iter() if el.tag.split("}")[-1] == "loc" and el.text]
    return ([], locs) if tag == "sitemapindex" else (locs, [])


def discover_from_sitemaps(fetcher: Fetcher, source: Source, declared: list[str]) -> list[str]:
    queue = deque(declared or [urljoin(source.base_url, c) for c in SITEMAP_CANDIDATES])
    seen, pages = set(), []
    while queue and len(seen) < MAX_SITEMAPS:
        sm = queue.popleft()
        if sm in seen:
            continue
        seen.add(sm)
        r = fetcher.get(sm)
        if r is None:
            continue
        urls, children = parse_sitemap(r.text)
        pages.extend(urls)
        # pomijamy mapy obrazków, tagów, autorów itp.
        queue.extend(c for c in children if allowed(c, source) and "image" not in c.lower())
    return pages


def extract_main(html_text: str, url: str) -> dict | None:
    raw = trafilatura.extract(
        html_text, url=url, output_format="json", with_metadata=True,
        include_comments=False, include_tables=True, favor_precision=True,
    )
    if not raw:
        return None
    data = json.loads(raw)
    text = (data.get("text") or "").strip()
    if len(text) < MIN_TEXT_CHARS:
        return None
    return {"title": data.get("title") or "", "published": data.get("date") or "", "text": text}


def page_links(html_text: str, url: str) -> list[str]:
    try:
        tree = lxml_html.fromstring(html_text)
    except (ValueError, lxml_html.etree.ParserError):
        return []
    return [urljoin(url, h) for h in tree.xpath("//a/@href") if not h.startswith(("mailto:", "tel:", "javascript:"))]


def crawl_source(source: Source, max_pages: int | None = None, conn=None, fetcher: Fetcher | None = None) -> dict:
    """Pobiera do `max_pages` stron ze źródła i zapisuje ich treść w bazie."""
    max_pages = max_pages or source.max_pages
    fetcher = fetcher or Fetcher()
    own_conn = conn is None
    conn = conn or db.connect()

    rp, declared = load_robots(fetcher, source)
    candidates = discover_from_sitemaps(fetcher, source, declared)
    log.info("[%s] mapa witryny: %d adresów", source.name, len(candidates))

    queue = deque(dict.fromkeys(canonical(u) for u in candidates + source.seeds))
    seen: set[str] = set()
    result = {"fetched": 0, "saved_new_or_changed": 0, "skipped": 0}

    while queue and result["fetched"] < max_pages:
        url = queue.popleft()
        if url in seen:
            continue
        seen.add(url)
        if not same_site(url, source.base_url) or not allowed(url, source) or not rp.can_fetch(USER_AGENT, url):
            result["skipped"] += 1
            continue
        r = fetcher.get(url)
        if r is None or "html" not in r.headers.get("Content-Type", ""):
            result["skipped"] += 1
            continue
        result["fetched"] += 1

        # gdy mapa witryny była uboga - idziemy po linkach
        if len(candidates) < max_pages:
            for link in page_links(r.text, url):
                link = canonical(link)
                if link not in seen and same_site(link, source.base_url):
                    queue.append(link)

        content = extract_main(r.text, url)
        if content is None:
            continue
        changed = db.upsert_page(
            conn, url=url, source=source.name, region=source.region, lang=source.lang,
            title=content["title"], published=content["published"], text=content["text"],
            content_hash=hashlib.sha256(content["text"].encode()).hexdigest(),
            fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        result["saved_new_or_changed"] += int(changed)
        if result["fetched"] % 10 == 0:
            conn.commit()
            log.info("[%s] %s", source.name, result)

    conn.commit()
    if own_conn:
        conn.close()
    log.info("[%s] koniec: %s", source.name, result)
    return result
