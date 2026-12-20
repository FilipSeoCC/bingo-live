"""Konfiguracja: źródła, modele, ścieżki."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("TRAVEL_AI_DATA", ROOT / "data"))
DB_PATH = DATA_DIR / "knowledge.db"
SITE_DIR = DATA_DIR / "site"

# Modele: domyślnie Opus 5.5. Ekstrakcja to praca masowa - żeby obniżyć koszt
# ~40x, ustaw TRAVEL_AI_EXTRACT_MODEL=claude-haiku-5-5 (warto porównać jakość na próbce).
EXTRACT_MODEL = os.environ.get("TRAVEL_AI_EXTRACT_MODEL", "claude-opus-5-5")
CHAT_MODEL = os.environ.get("TRAVEL_AI_CHAT_MODEL", "claude-opus-5-5")

# Generyczny identyfikator bota - bez danych osobowych.
USER_AGENT = "TravelKnowledgeBot/0.1 (+research crawler; respects robots.txt)"
REQUEST_DELAY_S = float(os.environ.get("TRAVEL_AI_DELAY", "2.0"))
MIN_TEXT_CHARS = 500

# Fragmenty URL, których nie warto pobierać (archiwa, tagi, logowanie, pliki).
DEFAULT_DENY = [
    "/tag/", "/tags/", "/category/", "/kategoria/", "/author/", "/autor/",
    "/page/", "/feed", "/wp-admin", "/wp-login", "/wp-json", "/cart", "/koszyk",
    "/login", "/konto", "/my-account", "?replytocom", "/comment", "/search",
    "?s=", "/print/", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf", ".zip",
    "/privacy", "/polityka", "/regulamin", "/cookies", "/kontakt", "/contact",
]


@dataclass
class Source:
    name: str
    base_url: str
    lang: str
    region: str
    seeds: list[str] = field(default_factory=list)
    allow: list[str] = field(default_factory=list)  # jeśli puste: cała domena
    deny: list[str] = field(default_factory=lambda: list(DEFAULT_DENY))
    max_pages: int = 150


SOURCES: list[Source] = [
    Source(
        name="prowansja.pl",
        base_url="https://prowansja.pl/",
        lang="pl",
        region="prowansja",
        seeds=["https://prowansja.pl/"],
    ),
    Source(
        name="frenchriviera.travel",
        base_url="https://frenchriviera.travel/",
        lang="en",
        region="lazurowe-wybrzeze",
        seeds=["https://frenchriviera.travel/"],
    ),
    Source(
        # Oficjalny serwis turystyczny departamentu Bouches-du-Rhône (FR) -
        # wiedza, której polski turysta zwykle nie czyta.
        name="myprovence.fr",
        base_url="https://www.myprovence.fr/",
        lang="fr",
        region="prowansja",
        seeds=["https://www.myprovence.fr/"],
    ),
]


def get_source(name: str) -> Source:
    for s in SOURCES:
        if s.name == name:
            return s
    raise KeyError(f"Nieznane źródło: {name}. Dostępne: {[s.name for s in SOURCES]}")
