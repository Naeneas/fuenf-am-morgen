# Fünf am Morgen

Private, ruhige News-App: fünf Themen, je eine Meldung pro Tag.

- `scripts/verkehr.py` – holt jeden Morgen die Baustellen auf der Strecke Buttikon – Zürich
- `web/` – die App (wird über GitHub Pages ausgeliefert, auf dem Handy zum Homescreen hinzufügen)
- `.github/workflows/morgenlauf.yml` – läuft täglich um 05:30 (Winterzeit)

Keys nie in den Code, nur unter Settings › Secrets and variables › Actions:
- `OTD_API_KEY` – opentransportdata.swiss (für ASTRA)
- `ANTHROPIC_API_KEY` – später für die Zusammenfassungen
