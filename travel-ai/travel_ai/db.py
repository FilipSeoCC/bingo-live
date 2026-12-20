"""Baza wiedzy w SQLite: strony, fakty, pytania + wyszukiwanie pełnotekstowe (FTS5)."""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    url TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    region TEXT NOT NULL,
    lang TEXT NOT NULL,
    title TEXT,
    published TEXT,
    text TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    extracted_hash TEXT,
    summary TEXT
);
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY,
    page_url TEXT NOT NULL REFERENCES pages(url) ON DELETE CASCADE,
    region TEXT NOT NULL,
    place TEXT,
    area TEXT,
    category TEXT NOT NULL,
    statement TEXT NOT NULL,
    months TEXT,          -- JSON lista 1-12
    audience TEXT,        -- JSON lista tagów
    is_tip INTEGER NOT NULL DEFAULT 0,
    time_sensitive INTEGER NOT NULL DEFAULT 0,
    confidence TEXT
);
CREATE INDEX IF NOT EXISTS facts_page ON facts(page_url);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY,
    page_url TEXT NOT NULL REFERENCES pages(url) ON DELETE CASCADE,
    region TEXT NOT NULL,
    question TEXT NOT NULL,
    normalized TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS questions_norm ON questions(normalized);
CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
    place, area, category, statement, tags,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def session(path: Path = DB_PATH):
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", text.replace("ł", "l")).strip()


def upsert_page(conn, *, url, source, region, lang, title, published, text, content_hash, fetched_at) -> bool:
    """Zapisuje stronę. Zwraca True, jeśli treść jest nowa lub się zmieniła."""
    row = conn.execute("SELECT content_hash FROM pages WHERE url = ?", (url,)).fetchone()
    if row and row["content_hash"] == content_hash:
        conn.execute("UPDATE pages SET fetched_at = ? WHERE url = ?", (fetched_at, url))
        return False
    conn.execute(
        """INSERT INTO pages (url, source, region, lang, title, published, text, content_hash, fetched_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(url) DO UPDATE SET title=excluded.title, published=excluded.published,
             text=excluded.text, content_hash=excluded.content_hash, fetched_at=excluded.fetched_at""",
        (url, source, region, lang, title, published, text, content_hash, fetched_at),
    )
    return True


def pages_to_extract(conn, source: str | None = None, limit: int | None = None):
    sql = "SELECT * FROM pages WHERE (extracted_hash IS NULL OR extracted_hash != content_hash)"
    args: list = []
    if source:
        sql += " AND source = ?"
        args.append(source)
    sql += " ORDER BY fetched_at"
    if limit:
        sql += " LIMIT ?"
        args.append(limit)
    return conn.execute(sql, args).fetchall()


def replace_extraction(conn, page, extraction) -> None:
    """Podmienia fakty i pytania dla strony na wynik nowej ekstrakcji."""
    url, region = page["url"], page["region"]
    old_ids = [r["id"] for r in conn.execute("SELECT id FROM facts WHERE page_url = ?", (url,))]
    for fid in old_ids:
        conn.execute("DELETE FROM facts_fts WHERE rowid = ?", (fid,))
    conn.execute("DELETE FROM facts WHERE page_url = ?", (url,))
    conn.execute("DELETE FROM questions WHERE page_url = ?", (url,))

    for f in extraction.facts:
        months = sorted({m for m in f.months if 1 <= m <= 12})
        cur = conn.execute(
            """INSERT INTO facts (page_url, region, place, area, category, statement, months, audience,
                                  is_tip, time_sensitive, confidence)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (url, region, f.place, f.area, f.category, f.statement, json.dumps(months),
             json.dumps(f.audience), int(f.is_tip), int(f.time_sensitive), f.confidence),
        )
        tags = " ".join(f.audience + [MONTH_NAMES[m] for m in months])
        conn.execute(
            "INSERT INTO facts_fts (rowid, place, area, category, statement, tags) VALUES (?, ?, ?, ?, ?, ?)",
            (cur.lastrowid, f.place, f.area, f.category, f.statement, tags),
        )
    for q in extraction.questions:
        conn.execute(
            "INSERT INTO questions (page_url, region, question, normalized) VALUES (?, ?, ?, ?)",
            (url, region, q.strip(), normalize(q)),
        )
    conn.execute(
        "UPDATE pages SET extracted_hash = content_hash, summary = ? WHERE url = ?",
        (extraction.page_summary, url),
    )


MONTH_NAMES = {
    1: "styczen", 2: "luty", 3: "marzec", 4: "kwiecien", 5: "maj", 6: "czerwiec",
    7: "lipiec", 8: "sierpien", 9: "wrzesien", 10: "pazdziernik", 11: "listopad", 12: "grudzien",
}

# Najczęstsze polskie słowa bez znaczenia dla wyszukiwania.
STOPWORDS = set(
    """a aby ale albo bo by być czy dla do gdzie i ile im ja jak jaki jaka jakie jest
    jestem już kiedy ktory ktora ktore lub ma mam mi mnie moge można na nad nie niz o od
    po pod przez przy sa sie są tak tam to tu w we wiec warto z za ze że co czym jakim
    the of and in to for is what where when how with""".split()
)


def fts_query(question: str) -> str:
    """Zamienia pytanie na zapytanie FTS5. Prosty 'stemming': prefiks 5 znaków
    (lawenda/lawendy/lawendowe -> lawen*). Wystarczy na PoC; docelowo embeddingi."""
    words = [w for w in normalize(question).split() if w not in STOPWORDS and len(w) > 2]
    terms = []
    for w in dict.fromkeys(words):
        terms.append(f'"{w[:5]}"*' if len(w) > 5 else f'"{w}"*')
    return " OR ".join(terms)


def search_facts(conn, question: str, region: str | None = None, limit: int = 40):
    q = fts_query(question)
    if not q:
        return []
    sql = """SELECT f.*, p.title AS page_title, p.source AS source, bm25(facts_fts) AS score
             FROM facts_fts JOIN facts f ON f.id = facts_fts.rowid JOIN pages p ON p.url = f.page_url
             WHERE facts_fts MATCH ?"""
    args: list = [q]
    if region:
        sql += " AND f.region = ?"
        args.append(region)
    sql += " ORDER BY score LIMIT ?"
    args.append(limit)
    return conn.execute(sql, args).fetchall()


def stats(conn) -> dict:
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "pages": one("SELECT COUNT(*) FROM pages"),
        "pages_extracted": one("SELECT COUNT(*) FROM pages WHERE extracted_hash = content_hash"),
        "facts": one("SELECT COUNT(*) FROM facts"),
        "questions": one("SELECT COUNT(*) FROM questions"),
        "by_source": {r[0]: r[1] for r in conn.execute("SELECT source, COUNT(*) FROM pages GROUP BY source")},
        "by_category": {r[0]: r[1] for r in conn.execute(
            "SELECT category, COUNT(*) FROM facts GROUP BY category ORDER BY 2 DESC")},
    }
