"""Asystent: odpowiada na pytania z bazy wiedzy, z przypisami do źródeł (citations)."""
from __future__ import annotations

import json
import logging
from collections import OrderedDict
from dataclasses import dataclass, field

import anthropic

from . import db
from .config import CHAT_MODEL

log = logging.getLogger(__name__)

SYSTEM = """Jesteś doradcą podróży po Prowansji i Lazurowym Wybrzeżu dla Polaków.
Odpowiadasz WYŁĄCZNIE na podstawie dostarczonych dokumentów (notatek z lokalnych przewodników i oficjalnych serwisów).

Jak odpowiadać:
- Po polsku, konkretnie, jak doświadczony znajomy, który tam mieszka. Najpierw sedno, potem szczegóły.
- Dopasuj odpowiedź do sytuacji pytającego (termin, dzieci, auto lub jego brak, budżet).
- Gdy to pomaga, zaproponuj plan (np. dzień po dniu) albo porównanie opcji.
- Informacje oznaczone jako zmienne (ceny, godziny) podawaj z dopiskiem, że trzeba je sprawdzić przed wyjazdem.
- Jeśli dokumenty nie wystarczają, powiedz wprost, czego brakuje. Nie zmyślaj i nie uzupełniaj wiedzą spoza dokumentów.
- Nie wspominaj o "dokumentach" ani "notatkach" - po prostu odpowiadaj."""


@dataclass
class Answer:
    text: str
    sources: list[dict] = field(default_factory=list)
    facts_used: int = 0


def build_documents(rows) -> tuple[list[dict], list[dict]]:
    """Grupuje fakty według strony źródłowej: jeden dokument = jedno źródło."""
    grouped: OrderedDict[str, dict] = OrderedDict()
    for r in rows:
        g = grouped.setdefault(r["page_url"], {"title": r["page_title"] or r["source"], "source": r["source"], "lines": []})
        meta = []
        if r["place"]:
            meta.append(r["place"] + (f" ({r['area']})" if r["area"] else ""))
        months = json.loads(r["months"] or "[]")
        if months:
            meta.append("miesiące: " + ",".join(map(str, months)))
        if r["is_tip"]:
            meta.append("porada")
        if r["time_sensitive"]:
            meta.append("ZMIENNE - sprawdzić")
        g["lines"].append(f"- {r['statement']}" + (f" [{'; '.join(meta)}]" if meta else ""))

    docs, sources = [], []
    for url, g in grouped.items():
        docs.append({
            "type": "document",
            "source": {"type": "text", "media_type": "text/plain", "data": "\n".join(g["lines"])},
            "title": g["title"],
            "context": f"Źródło: {g['source']} - {url}",
            "citations": {"enabled": True},
        })
        sources.append({"url": url, "title": g["title"], "source": g["source"]})
    return docs, sources


def render(content, sources: list[dict]) -> tuple[str, list[dict]]:
    """Składa tekst odpowiedzi z przypisami [n] i zwraca listę faktycznie cytowanych źródeł."""
    out, used = [], {}
    for block in content:
        if getattr(block, "type", None) != "text":
            continue
        out.append(block.text)
        marks = []
        for c in getattr(block, "citations", None) or []:
            idx = getattr(c, "document_index", None)
            if idx is None or idx >= len(sources):
                continue
            n = used.setdefault(idx, len(used) + 1)
            if n not in marks:
                marks.append(n)
        if marks:
            out.append("".join(f"[{n}]" for n in marks))
    cited = [dict(sources[i], n=n) for i, n in sorted(used.items(), key=lambda kv: kv[1])]
    return "".join(out).strip(), cited


def answer(question: str, client: anthropic.Anthropic | None = None, region: str | None = None,
           history: list[dict] | None = None, conn=None) -> Answer:
    own = conn is None
    conn = conn or db.connect()
    try:
        rows = db.search_facts(conn, question, region=region, limit=40)
    finally:
        if own:
            conn.close()
    if not rows:
        return Answer("Nie mam jeszcze w bazie informacji na ten temat. Spróbuj zapytać inaczej "
                      "albo o konkretne miejsce (np. Gordes, Camargue, Nicea).")

    docs, sources = build_documents(rows)
    client = client or anthropic.Anthropic()
    messages = list(history or [])
    messages.append({"role": "user", "content": [*docs, {"type": "text", "text": question}]})

    response = client.beta.messages.create(
        model=CHAT_MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "medium"},
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=messages,
    )
    if response.stop_reason == "refusal":
        return Answer("Nie mogę odpowiedzieć na to pytanie.")
    text, cited = render(response.content, sources)
    return Answer(text=text, sources=cited, facts_used=len(rows))
