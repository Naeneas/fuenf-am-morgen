"""Verkehr fuer die Strecke Buttikon - Lachen - A3 - Zuerich.

Holt Baustellen von offiziellen Quellen und schreibt web/data/verkehr.json.
Quellen:
  - Kanton Zuerich: Baustellen Kantonsstrassen (OGD WFS, GeoJSON)
  - ASTRA (Nationalstrassen): via opentransportdata.swiss, braucht OTD_API_KEY (folgt)
  - Kanton Schwyz: noch offen (keine bekannte Schnittstelle)
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "web" / "data" / "verkehr.json"

# Grober Korridor in LV95 (EPSG:2056): Zuerich bis Buttikon, linkes Seeufer
BBOX = (2676000, 1218000, 2716000, 1252000)

# Gemeinden auf eurer Strecke (linkes Seeufer + A3). Einfach ergaenzen/streichen.
STRECKE_GEMEINDEN = [
    "Zürich", "Kilchberg", "Rüschlikon", "Adliswil", "Thalwil",
    "Oberrieden", "Horgen", "Wädenswil", "Richterswil",
]

ZH_WFS = "https://maps.zh.ch/wfs/OGDZHWFS"
UA = {"User-Agent": "fuenf-am-morgen/0.1 (privat)"}
VORSCHAU_TAGE = 7


def get(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def zh_layer_name():
    """Layername aus GetCapabilities suchen statt fest verdrahten."""
    caps = get(f"{ZH_WFS}?Service=WFS&Request=GetCapabilities").decode("utf-8", "replace")
    names = re.findall(r"<(?:wfs:)?Name>([^<]+)</(?:wfs:)?Name>", caps)
    hits = [n for n in names if "baustell" in n.lower() and "str" in n.lower()]
    if not hits:
        hits = [n for n in names if "baustell" in n.lower()]
    if not hits:
        raise RuntimeError("Kein Baustellen-Layer im ZH-WFS gefunden")
    return hits[0]


def parse_date(s):
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%d.%m.%Y"):
        try:
            return datetime.strptime(str(s)[:19].rstrip("Z"), fmt.rstrip("Z")).date()
        except ValueError:
            continue
    return None


def relevant(beginn, ende, heute):
    """Laeuft heute oder startet in den naechsten Tagen."""
    if ende and ende < heute:
        return False
    if beginn and beginn > heute + timedelta(days=VORSCHAU_TAGE):
        return False
    return True


def zh_baustellen(heute):
    layer = zh_layer_name()
    params = {
        "Service": "WFS",
        "Version": "2.0.0",
        "Request": "GetFeature",
        "TypeNames": layer,
        "outputFormat": "application/json; subtype=geojson",
        "bbox": ",".join(str(v) for v in BBOX) + ",urn:ogc:def:crs:EPSG::2056",
    }
    data = json.loads(get(f"{ZH_WFS}?{urllib.parse.urlencode(params)}"))
    out = []
    for f in data.get("features", []):
        p = {k.lower(): v for k, v in (f.get("properties") or {}).items()}
        beginn = parse_date(p.get("datum_baubeginn"))
        ende = parse_date(p.get("datum_bauende"))
        if not relevant(beginn, ende, heute):
            continue
        gemeinden = ",".join(str(p.get(k) or "") for k in ("gemeindename", "weiteregemeinden"))
        namen = [n.strip().lower() for n in re.split(r"[,;/]", gemeinden) if n.strip()]
        if not any(n.startswith(g.lower()) for n in namen for g in STRECKE_GEMEINDEN):
            continue
        out.append({
            "typ": "baustelle",
            "ort": ", ".join(x for x in [p.get("strassenname"), p.get("gemeindename")] if x),
            "was": p.get("beschreibung") or "",
            "verkehr": p.get("verkehrsfuehrung") or "",
            "von": beginn.isoformat() if beginn else None,
            "bis": ende.isoformat() if ende else None,
            "neu": bool(beginn and beginn > heute),
            "quelle": "Kanton Zürich",
        })
    return out, layer


def astra_meldungen(heute):
    if not os.environ.get("OTD_API_KEY"):
        return [], "übersprungen: OTD_API_KEY fehlt"
    # TODO: DATEX II Verkehrsmeldungen von opentransportdata.swiss abfragen
    return [], "noch nicht umgesetzt"


def main():
    heute = datetime.now(timezone.utc).astimezone().date()
    meldungen, protokoll = [], {}

    for name, fn in (("zh", zh_baustellen), ("astra", astra_meldungen)):
        try:
            items, info = fn(heute)
            meldungen += items
            uebersprungen = info.startswith("übersprungen") or info.startswith("noch nicht")
            protokoll[name] = {"ok": None if uebersprungen else True, "anzahl": len(items), "info": info}
        except Exception as e:  # eine Quelle darf ausfallen, der Rest laeuft weiter
            protokoll[name] = {"ok": False, "fehler": str(e)[:300]}

    meldungen.sort(key=lambda m: (m["neu"], m["von"] or ""))
    result = {
        "stand": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "strecke": "Buttikon – Lachen – A3 – Zürich",
        "zaehler": {
            "baustellen": sum(1 for m in meldungen if m["typ"] == "baustelle" and not m["neu"]),
            "sperrungen": sum(1 for m in meldungen if m["typ"] == "sperrung" and not m["neu"]),
            "neu": sum(1 for m in meldungen if m["neu"]),
        },
        "meldungen": meldungen,
        "quellen": protokoll,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(protokoll, ensure_ascii=False))
    if not any(v.get("ok") is True for v in protokoll.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
