"""Generator stron pod SEO/AEO: jedno realne pytanie turysty = jedna podstrona z odpowiedzią,
źródłami i danymi strukturalnymi FAQPage (schema.org), które chętnie czytają Google i modele AI."""
from __future__ import annotations

import html
import json
import logging
import re
import unicodedata
from datetime import date

import anthropic

from . import chat, db
from .config import SITE_DIR

log = logging.getLogger(__name__)


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower().replace("ł", "l"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:80]


def top_questions(conn, region: str | None = None, limit: int = 20) -> list[dict]:
    """Pytania, które pojawiają się przy wielu stronach = najsilniejszy sygnał popytu."""
    sql = """SELECT normalized, MIN(question) AS question, COUNT(DISTINCT page_url) AS pages
             FROM questions {where} GROUP BY normalized ORDER BY pages DESC, LENGTH(normalized) LIMIT ?"""
    where, args = ("WHERE region = ?", [region]) if region else ("", [])
    return [dict(r) for r in conn.execute(sql.format(where=where), [*args, limit])]


def paragraphs(text: str) -> str:
    """Bardzo prosty markdown -> HTML (akapity, listy, pogrubienia)."""
    out = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.strip().splitlines()
        esc = lambda s: re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html.escape(s))  # noqa: E731
        if all(re.match(r"^\s*([-*]|\d+\.)\s+", ln) for ln in lines):
            items = "".join(f"<li>{esc(re.sub(r'^\s*([-*]|\d+\.)\s+', '', ln))}</li>" for ln in lines)
            out.append(f"<ul>{items}</ul>")
        elif lines and lines[0].startswith("#"):
            out.append(f"<h2>{esc(lines[0].lstrip('# '))}</h2>" + "".join(f"<p>{esc(ln)}</p>" for ln in lines[1:]))
        else:
            out.append(f"<p>{esc(' '.join(lines))}</p>")
    return "\n".join(out)


PAGE = """<!DOCTYPE html>
<html lang="pl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><meta name="description" content="{description}">
<script type="application/ld+json">{jsonld}</script>
<style>body{{font:17px/1.6 system-ui,sans-serif;max-width:720px;margin:2rem auto;padding:0 1rem;color:#222}}
h1{{line-height:1.25}} .src{{font-size:.9em;color:#555;border-top:1px solid #ddd;margin-top:2rem;padding-top:1rem}}
.upd{{color:#777;font-size:.9em}}</style></head><body>
<p><a href="index.html">← Wszystkie pytania</a></p>
<h1>{h1}</h1><p class="upd">Aktualizacja: {updated}</p>
{body}
<div class="src"><strong>Źródła:</strong><ol>{sources}</ol></div>
</body></html>"""


def build(region: str | None = "prowansja", limit: int = 20) -> list[str]:
    SITE_DIR.mkdir(parents=True, exist_ok=True)
    client = anthropic.Anthropic()
    written = []
    with db.session() as conn:
        questions = top_questions(conn, region=region, limit=limit)
        for q in questions:
            ans = chat.answer(q["question"], client=client, region=region, conn=conn)
            if not ans.sources:
                continue
            plain = re.sub(r"\[\d+\]", "", ans.text)
            jsonld = {
                "@context": "https://schema.org", "@type": "FAQPage",
                "dateModified": date.today().isoformat(),
                "mainEntity": [{"@type": "Question", "name": q["question"],
                                "acceptedAnswer": {"@type": "Answer", "text": plain}}],
            }
            sources = "".join(
                f'<li><a href="{html.escape(s["url"])}" rel="nofollow">{html.escape(s["title"])}</a> ({html.escape(s["source"])})</li>'
                for s in ans.sources
            )
            slug = slugify(q["question"])
            (SITE_DIR / f"{slug}.html").write_text(PAGE.format(
                title=html.escape(q["question"]), h1=html.escape(q["question"]),
                description=html.escape(plain[:155]), jsonld=json.dumps(jsonld, ensure_ascii=False).replace("</", "<\\/"),
                updated=date.today().isoformat(), body=paragraphs(ans.text), sources=sources,
            ), encoding="utf-8")
            written.append((slug, q["question"]))
            log.info("Strona: %s", slug)

    items = "".join(f'<li><a href="{s}.html">{html.escape(t)}</a></li>' for s, t in written)
    (SITE_DIR / "index.html").write_text(
        f'<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>Prowansja - pytania i odpowiedzi</title></head>'
        f'<body style="font:17px/1.6 system-ui;max-width:720px;margin:2rem auto"><h1>Prowansja: pytania i odpowiedzi</h1><ul>{items}</ul></body></html>',
        encoding="utf-8",
    )
    return [s for s, _ in written]
