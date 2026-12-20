# Travel AI: asystent podróży na wiedzy lokalnych przewodników (PoC: Prowansja)

Pipeline: **crawl → ekstrakcja faktów (Claude) → baza wiedzy → czat ze źródłami + podstrony SEO/AEO**.

```
strony przewodników ──crawl──► pages (czysty tekst artykułu)
                                  │
                            extract (Claude, structured outputs)
                                  ▼
          facts (fakty po polsku, własnymi słowami: miejsce, kategoria, miesiące, dla kogo, porada?)
          questions (pytania, które turysta zadałby Google/ChatGPT → sygnał popytu)
                                  │
             ┌────────────────────┴───────────────────┐
     ask / serve (czat z przypisami [1])     pages (podstrony Q&A + schema.org FAQPage)
```

## Uruchomienie

Wymaga Pythona 3.12+.

```bash
pip install -r requirements.txt
ant auth login   # albo: export ANTHROPIC_API_KEY=...

python -m travel_ai crawl --source prowansja.pl --max 100   # pobierz strony
python -m travel_ai extract --limit 20                      # fakty z 20 stron (najpierw mała próbka)
python -m travel_ai stats
python -m travel_ai questions                               # o co pytają turyści
python -m travel_ai ask "Gdzie zobaczyć lawendę na początku lipca bez auta?"
python -m travel_ai serve                                   # czat na http://localhost:8000
python -m travel_ai pages --limit 20                        # podstrony do data/site/
```

Testy offline (bez sieci i API): `python -m pytest -q tests`.

## Źródła

Lista źródeł jest w `travel_ai/config.py` (`SOURCES`). Obecnie: prowansja.pl, frenchriviera.travel i myprovence.fr (oficjalny serwis po francusku). Nowe źródło to jeden wpis.

## Zasady (żeby to było legalne i dobrze widziane przez Google)

- Crawler respektuje `robots.txt`, robi przerwy między zapytaniami (domyślnie 2 s) i zwalnia przy błędach 429/5xx.
- **Nie przechowujemy ani nie publikujemy tekstu źródeł.** Model zapisuje fakty po polsku, własnymi słowami.
  Fakty nie są chronione prawem autorskim, konkretne sformułowania i zdjęcia są.
- Każda odpowiedź i podstrona linkuje do źródeł. To uczciwe wobec autorów i pomaga w AEO, bo modele AI chętniej cytują strony ze źródłami.
- Wartość dodana, którą musi mieć każda podstrona: kilka źródeł w jednej odpowiedzi, tłumaczenie wiedzy z FR/EN,
  personalizacja (termin, dzieci, auto) i struktura. Samo przepisanie tekstu Google karze jako "scaled content abuse".

## Koszty

Domyślny model to `claude-opus-5-5` (zmienne `TRAVEL_AI_EXTRACT_MODEL` i `TRAVEL_AI_CHAT_MODEL`).
Ekstrakcja to praca masowa: `TRAVEL_AI_EXTRACT_MODEL=claude-haiku-5-5` obniża jej koszt około 40 razy. Warto porównać jakość faktów na 10 stronach.
Gdy model odmówi odpowiedzi, API samo ponawia zapytanie na modelu zapasowym (server-side fallbacks).

## Dalsze kroki

1. Embeddingi zamiast prostego wyszukiwania prefiksowego (lepsza trafność przy odmianie polskich słów).
2. Scalanie powtarzających się faktów z wielu źródeł i oznaczanie sprzeczności.
3. Pytania z grup FB (ręcznie lub przez eksport) jako dodatkowy sygnał popytu.
4. Linki afiliacyjne (noclegi, wycieczki, wynajem aut) w odpowiedziach i na podstronach.
