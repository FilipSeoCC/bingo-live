"""Ekstrakcja faktów ze strony przez Claude (structured outputs).

Fakty są zapisywane WŁASNYMI SŁOWAMI po polsku - nie kopiujemy tekstu źródła,
bierzemy z niego wiedzę (fakty nie są chronione prawem autorskim, konkretne sformułowania tak).
"""
from __future__ import annotations

import logging
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

from . import db
from .config import EXTRACT_MODEL

log = logging.getLogger(__name__)

Category = Literal[
    "atrakcja", "miasteczko", "przyroda", "plaza", "jedzenie", "wino", "targ", "wydarzenie",
    "nocleg", "transport", "praktyczne", "trasa", "ostrzezenie", "aktywnosc", "zakupy", "pogoda",
]
Audience = Literal[
    "rodziny", "pary", "seniorzy", "budzet", "luksus", "bez_auta", "piesi", "rowerzysci",
    "smakosze", "fotografowie", "kamper",
]


class Fact(BaseModel):
    place: str = Field(description="Nazwa miejsca (miasto, wieś, atrakcja). Pusty tekst, jeśli fakt jest ogólny.")
    area: str = Field(description="Większy obszar, np. Luberon, Alpilles, Camargue, Nicea, Var. Pusty, jeśli nieznany.")
    category: Category
    statement: str = Field(description="1-2 zdania po polsku, własnymi słowami, konkretnie i praktycznie.")
    months: list[int] = Field(description="Miesiące 1-12, których fakt dotyczy (np. kwitnienie lawendy). Pusta lista, jeśli bez znaczenia.")
    audience: list[Audience]
    is_tip: bool = Field(description="True dla praktycznej porady/insidera, której nie ma w typowym przewodniku.")
    time_sensitive: bool = Field(description="True dla cen, godzin otwarcia, rozkładów - rzeczy, które szybko się dezaktualizują.")
    confidence: Literal["wysoka", "srednia", "niska"]


class PageExtraction(BaseModel):
    page_summary: str = Field(description="2-3 zdania po polsku: o czym jest strona.")
    facts: list[Fact]
    questions: list[str] = Field(
        description="5-12 pytań po polsku, które realny turysta wpisałby w Google lub ChatGPT, a na które ta strona odpowiada."
    )


SYSTEM = """Jesteś redaktorem bazy wiedzy turystycznej dla polskich podróżników (Prowansja, Lazurowe Wybrzeże i okolice).
Dostajesz treść jednej strony internetowej. Wyciągnij z niej WIEDZĘ, nie tekst.

Zasady:
- Każdy fakt pisz po polsku, własnymi słowami. Nigdy nie kopiuj zdań ze źródła.
- Jeden fakt = jedna konkretna, sprawdzalna informacja przydatna przy planowaniu wyjazdu
  (co, gdzie, kiedy, dla kogo, ile czasu, jak dojechać, na co uważać).
- Priorytet: porady praktyczne i insiderskie, sezonowość, logistyka, pułapki, porównania miejsc.
- Pomijaj: autopromocję autora, oferty jego usług, reklamy, ogólniki ("piękne miejsce"),
  opinie bez konkretu, informacje o samej stronie.
- Ceny, godziny i rozkłady oznaczaj time_sensitive=true i podawaj z rokiem, jeśli strona go podaje.
- Jeśli strona nie zawiera przydatnej wiedzy podróżniczej, zwróć pustą listę faktów i pytań.
- Nie zmyślaj niczego, czego nie ma w tekście."""

MAX_INPUT_CHARS = 60_000  # długie strony skracamy do rozsądnego rozmiaru (pojedynczy artykuł rzadko jest dłuższy)


def make_client() -> anthropic.Anthropic:
    return anthropic.Anthropic()


def extract_page(client: anthropic.Anthropic, page) -> PageExtraction | None:
    text = page["text"]
    if len(text) > MAX_INPUT_CHARS:
        log.info("Strona %s ma %d znaków - przycinam do %d", page["url"], len(text), MAX_INPUT_CHARS)
        text = text[:MAX_INPUT_CHARS]
    user = (
        f"Źródło: {page['source']} (język: {page['lang']})\nURL: {page['url']}\n"
        f"Tytuł: {page['title']}\nData publikacji: {page['published'] or 'nieznana'}\n\n"
        f"<tresc_strony>\n{text}\n</tresc_strony>"
    )
    response = client.beta.messages.parse(
        model=EXTRACT_MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # gdy model odmówi, API samo ponawia na modelu zapasowym
        output_config={"effort": "low"},
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user}],
        output_format=PageExtraction,
    )
    if response.stop_reason == "refusal":
        log.warning("Odmowa dla %s", page["url"])
        return None
    if response.stop_reason == "max_tokens":
        log.warning("Ucięta odpowiedź dla %s", page["url"])
        return None
    return response.parsed_output


def run(source: str | None = None, limit: int | None = None) -> dict:
    client = make_client()
    done = failed = facts = 0
    with db.session() as conn:
        pages = db.pages_to_extract(conn, source=source, limit=limit)
        log.info("Do ekstrakcji: %d stron", len(pages))
        for page in pages:
            try:
                result = extract_page(client, page)
            except anthropic.RateLimitError:
                log.warning("Limit zapytań - przerywam, dokończ później tym samym poleceniem")
                break
            except anthropic.APIStatusError as e:
                log.warning("Błąd API dla %s: %s", page["url"], e)
                failed += 1
                continue
            if result is None:
                failed += 1
                continue
            db.replace_extraction(conn, page, result)
            conn.commit()
            done += 1
            facts += len(result.facts)
            log.info("[%d/%d] %s -> %d faktów", done, len(pages), page["url"], len(result.facts))
    return {"pages_done": done, "failed": failed, "facts": facts}
