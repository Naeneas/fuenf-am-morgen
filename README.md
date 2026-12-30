# Fünf am Morgen

Private, ruhige News-App: fünf Themen, je eine Meldung pro Tag.

- `scripts/verkehr.py` – holt neue grosse Baustellen auf Schweizer Nationalstrassen
- `scripts/news.py` – wählt und schreibt die Meldungen, `web/data/verlauf.json` verhindert Wiederholungen
- `web/` – die App (wird über GitHub Pages ausgeliefert, auf dem Handy zum Homescreen hinzufügen)
- `.github/workflows/morgenlauf.yml` – geplant für 05:07 Winterzeit, GitHub startet aber oft Stunden später

Die Wege unter «Unterwegs» (Adressen, Haltestellen) stehen nie im Repo, nur im Speicher des Handys.

Keys nie in den Code, nur unter Settings › Secrets and variables › Actions:
- `OTD_API_KEY` – opentransportdata.swiss (für ASTRA)
- `ANTHROPIC_API_KEY` – für die Zusammenfassungen
