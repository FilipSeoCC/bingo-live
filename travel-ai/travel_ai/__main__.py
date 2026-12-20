"""CLI: python -m travel_ai <polecenie>

  crawl   [--source NAZWA] [--max N]   pobierz strony źródeł do bazy
  extract [--source NAZWA] [--limit N] wyciągnij fakty z pobranych stron (Claude API)
  ask "pytanie"                        zapytaj asystenta
  questions [--limit N]                najczęstsze pytania turystów (sygnał popytu pod SEO)
  pages   [--limit N]                  wygeneruj podstrony pytanie-odpowiedź (SEO/AEO)
  stats                                statystyki bazy
  serve   [--port 8000]                uruchom stronę z czatem
"""
from __future__ import annotations

import argparse
import json
import logging

from . import config, db


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    p = argparse.ArgumentParser(prog="travel_ai", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("crawl"); c.add_argument("--source"); c.add_argument("--max", type=int)
    e = sub.add_parser("extract"); e.add_argument("--source"); e.add_argument("--limit", type=int)
    a = sub.add_parser("ask"); a.add_argument("question")
    q = sub.add_parser("questions"); q.add_argument("--limit", type=int, default=30)
    g = sub.add_parser("pages"); g.add_argument("--limit", type=int, default=20)
    sub.add_parser("stats")
    s = sub.add_parser("serve"); s.add_argument("--port", type=int, default=8000)
    args = p.parse_args()

    if args.cmd == "crawl":
        from . import crawl
        sources = [config.get_source(args.source)] if args.source else config.SOURCES
        for src in sources:
            print(src.name, crawl.crawl_source(src, max_pages=args.max))
    elif args.cmd == "extract":
        from . import extract
        print(extract.run(source=args.source, limit=args.limit))
    elif args.cmd == "ask":
        from . import chat
        ans = chat.answer(args.question)
        print(ans.text, "\n")
        for s in ans.sources:
            print(f"[{s['n']}] {s['title']} - {s['url']}")
    elif args.cmd == "questions":
        from . import pages
        with db.session() as conn:
            for r in pages.top_questions(conn, region=None, limit=args.limit):
                print(f"{r['pages']:>3}  {r['question']}")
    elif args.cmd == "pages":
        from . import pages
        print(pages.build(limit=args.limit))
    elif args.cmd == "stats":
        with db.session() as conn:
            print(json.dumps(db.stats(conn), indent=2, ensure_ascii=False))
    elif args.cmd == "serve":
        import uvicorn
        uvicorn.run("travel_ai.web:app", host="0.0.0.0", port=args.port)


if __name__ == "__main__":
    main()
