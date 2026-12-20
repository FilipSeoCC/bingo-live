"""Testy offline (bez sieci i bez API): crawler, baza, wyszukiwanie, składanie odpowiedzi."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from travel_ai import chat, crawl, db
from travel_ai.config import Source
from travel_ai.extract import Fact, PageExtraction

FIXTURE = (Path(__file__).parent / "fixtures" / "article.html").read_text(encoding="utf-8")


def test_extract_main_gets_article_text_only():
    out = crawl.extract_main(FIXTURE, "https://prowansja.pl/lawenda/")
    assert out and "Valensole" in out["text"]
    assert "Kontakt" not in out["text"]


def test_sitemap_parsing():
    index = '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><sitemap><loc>https://x.pl/post-sitemap.xml</loc></sitemap></sitemapindex>'
    urlset = '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://x.pl/a/</loc></url></urlset>'
    assert crawl.parse_sitemap(index) == ([], ["https://x.pl/post-sitemap.xml"])
    assert crawl.parse_sitemap(urlset) == (["https://x.pl/a/"], [])


def test_url_filters():
    src = Source(name="t", base_url="https://prowansja.pl/", lang="pl", region="prowansja")
    assert crawl.allowed("https://prowansja.pl/luberon-trasa/", src)
    assert not crawl.allowed("https://prowansja.pl/tag/lawenda/", src)
    assert crawl.same_site("https://www.prowansja.pl/a", src.base_url)
    assert not crawl.same_site("https://inna-strona.pl/x", src.base_url)


class FakeResponse:
    def __init__(self, text, ctype="text/html"):
        self.text, self.headers, self.status_code = text, {"Content-Type": ctype}, 200


class FakeFetcher:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url):
        self.calls.append(url)
        return FakeResponse(*self.pages[url]) if url in self.pages else None


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    yield c
    c.close()


def test_crawl_respects_robots_and_follows_links(conn):
    pages = {
        "https://prowansja.pl/robots.txt": ("User-agent: *\nDisallow: /prywatne/\n", "text/plain"),
        "https://prowansja.pl/": (FIXTURE.replace("/luberon-trasa/", "/prywatne/x/"),),
        "https://prowansja.pl/lawenda/": (FIXTURE,),
    }
    src = Source(name="prowansja.pl", base_url="https://prowansja.pl/", lang="pl", region="prowansja",
                 seeds=["https://prowansja.pl/", "https://prowansja.pl/lawenda/"])
    f = FakeFetcher(pages)
    res = crawl.crawl_source(src, max_pages=10, conn=conn, fetcher=f)
    assert "https://prowansja.pl/prywatne/x/" not in f.calls  # zablokowane przez robots.txt
    assert "https://inna-strona.pl/x" not in f.calls           # inna domena
    assert res["saved_new_or_changed"] == 2
    # ponowne pobranie tej samej treści nie oznacza zmiany
    res2 = crawl.crawl_source(src, max_pages=10, conn=conn, fetcher=FakeFetcher(pages))
    assert res2["saved_new_or_changed"] == 0


def _seed(conn):
    db.upsert_page(conn, url="https://prowansja.pl/lawenda/", source="prowansja.pl", region="prowansja", lang="pl",
                   title="Lawenda w Prowansji", published="2025-05-10", text="x" * 600, content_hash="h1",
                   fetched_at="2026-01-01")
    page = conn.execute("SELECT * FROM pages").fetchone()
    ext = PageExtraction(
        page_summary="O lawendzie.",
        facts=[
            Fact(place="Valensole", area="Alpes-de-Haute-Provence", category="przyroda",
                 statement="Na płaskowyżu Valensole lawenda kwitnie najwcześniej, od drugiej połowy czerwca; żniwa ruszają w połowie lipca.",
                 months=[6, 7, 13], audience=["fotografowie"], is_tip=True, time_sensitive=False, confidence="wysoka"),
            Fact(place="Opactwo Sénanque", area="Luberon", category="atrakcja",
                 statement="W szczycie sezonu parking przy opactwie Sénanque zapełnia się przed 10:00 - najlepiej przyjechać o świcie.",
                 months=[7], audience=["pary"], is_tip=True, time_sensitive=False, confidence="wysoka"),
        ],
        questions=["Kiedy kwitnie lawenda w Prowansji?", "Gdzie zobaczyć lawendę bez samochodu?"],
    )
    db.replace_extraction(conn, page, ext)
    return page, ext


def test_extraction_storage_and_search(conn):
    page, ext = _seed(conn)
    st = db.stats(conn)
    assert st["facts"] == 2 and st["questions"] == 2 and st["pages_extracted"] == 1
    assert db.pages_to_extract(conn) == []
    # odmiana: "lawendy", "lipcu" -> prefiksy; bez polskich znaków też działa
    hits = db.search_facts(conn, "Gdzie zobaczyć lawendy na poczatku lipca?")
    assert hits and "Valensole" in hits[0]["statement"]
    assert db.search_facts(conn, "Senanque parking")
    # miesiąc 13 odfiltrowany
    assert conn.execute("SELECT months FROM facts WHERE place='Valensole'").fetchone()[0] == "[6, 7]"
    # ponowna ekstrakcja podmienia, a nie dubluje
    db.replace_extraction(conn, page, ext)
    assert db.stats(conn)["facts"] == 2
    assert conn.execute("SELECT COUNT(*) FROM facts_fts").fetchone()[0] == 2


def test_documents_and_citation_rendering(conn):
    _seed(conn)
    rows = db.search_facts(conn, "lawenda Valensole Sénanque")
    docs, sources = chat.build_documents(rows)
    assert len(docs) == 1 and docs[0]["citations"] == {"enabled": True}
    assert "Valensole" in docs[0]["source"]["data"]
    content = [
        SimpleNamespace(type="thinking", thinking=""),
        SimpleNamespace(type="text", text="Najwcześniej w Valensole.", citations=[SimpleNamespace(document_index=0)]),
        SimpleNamespace(type="text", text=" Reszta.", citations=None),
    ]
    text, cited = chat.render(content, sources)
    assert text == "Najwcześniej w Valensole.[1] Reszta."
    assert cited[0]["n"] == 1 and cited[0]["url"] == "https://prowansja.pl/lawenda/"


def test_extraction_schema_is_strict_compatible():
    schema = PageExtraction.model_json_schema()
    assert set(schema["required"]) == {"page_summary", "facts", "questions"}
