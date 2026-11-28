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


ASTRA_URL = "https://api.opentransportdata.swiss/TDP/Soap_Datex2/TrafficSituations/Pull"
ASTRA_ACTION = "http://opentransportdata.swiss/TDP/Soap_Datex2/Pull/v1/pullTrafficMessages"
ASTRA_BODY = """<?xml version="1.0" encoding="utf-8"?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>
<d2LogicalModel xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" modelBaseVersion="2" xmlns="http://datex2.eu/schema/2/2_0">
<exchange><supplierIdentification><country>ch</country><nationalIdentifier>fuenf-am-morgen</nationalIdentifier></supplierIdentification>
<subscription><operatingMode>operatingMode1</operatingMode><subscriptionStartTime>2026-01-01T00:00:00+00:00</subscriptionStartTime>
<subscriptionState>active</subscriptionState><updateMethod>singleElementUpdate</updateMethod>
<target><address></address><protocol>http</protocol></target></subscription></exchange>
</d2LogicalModel></soap:Body></soap:Envelope>"""
DX = "{http://datex2.eu/schema/2/2_0}"
XSI_TYPE = "{http://www.w3.org/2001/XMLSchema-instance}type"

# Orte entlang A3 / Zuerichsee links, Buttikon bis Zuerich. Ergaenzen nach Bedarf.
ASTRA_ORTE = [
    "Reichenburg", "Lachen", "Altendorf", "Pfäffikon SZ", "Pfäffikon",
    "Wollerau", "Richterswil", "Wädenswil", "Horgen", "Thalwil", "Adliswil",
    "Wollishofen", "Brunau", "Zürich-Süd", "Seedamm",
]
ASTRA_TYPEN = {
    "Roadworks": "baustelle", "ConstructionWorks": "baustelle", "MaintenanceWorks": "baustelle",
    "RoadOrCarriagewayOrLaneManagement": "sperrung", "ReroutingManagement": "sperrung",
    "AbnormalTraffic": "stau", "Accident": "unfall",
}


def astra_text(text):
    """'Freigegeben: A3 Zürich -> Chur zwischen Anschluss X und Anschluss Y Sachlage: ... Verkehrsführung: ...'
    -> ('A3 X – Y', 'Baustelle, 1.0 km', 'auf einen Fahrstreifen verengt')"""
    t = re.sub(r"^\w+:\s*", "", text.strip())
    m = re.search(r"zwischen (.+?) und (.+?)(?= Sachlage:|$)", t)
    strip = lambda x: re.sub(r"^(Anschluss|Autobahndreieck|Autobahnkreuz|Verzweigung|Verzweigung)\s+", "", x.strip())
    if m:
        a, b = strip(strip(m.group(1))), strip(strip(m.group(2)))
        ort = f"A3 {min(a, b)} – {max(a, b)}"
    else:
        ort = "A3"
    sach = re.search(r"Sachlage:\s*(.+?)(?= Verkehrsführung:|$)", t)
    fuehr = re.search(r"Verkehrsführung:\s*(.+)$", t)
    was = sach.group(1).replace("Verkehrsbehinderung ", "").replace("Länge [km]", "").strip(" ,") if sach else t[:200]
    was = re.sub(r",\s*([\d.]+)$", r", \1 km", was)
    verkehr = re.split(r"\s*Zusatz \d+:", fuehr.group(1))[0] if fuehr else ""
    verkehr = verkehr.replace("Fahrbahnverengung ", "").replace("veränderte Verkehrsführung ", "").strip()
    return ort, was[:160], verkehr[:200]


def astra_meldungen(heute):
    key = os.environ.get("OTD_API_KEY")
    if not key:
        return [], "übersprungen: OTD_API_KEY fehlt"
    import xml.etree.ElementTree as ET
    req = urllib.request.Request(ASTRA_URL, data=ASTRA_BODY.encode("utf-8"), method="POST", headers={
        **UA,
        "Content-Type": "text/xml; charset=utf-8",
        "SOAPAction": ASTRA_ACTION,
        "Authorization": f"Bearer {key}",
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    if raw[:2] == b"\x1f\x8b":
        import gzip
        raw = gzip.decompress(raw)
    raw = raw.lstrip(b"\xef\xbb\xbf \r\n\t")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise RuntimeError(f"{e}; Antwort beginnt mit {raw[:120]!r}")

    out, total, a3 = [], 0, 0
    for sit in root.iter(f"{DX}situation"):
        total += 1
        for rec in sit.findall(f"{DX}situationRecord"):
            status = (rec.findtext(f"{DX}validity/{DX}validityStatus") or "").lower()
            if status in ("revoked", "cancelled", "archived"):
                continue
            texte = {}
            for v in rec.iter(f"{DX}value"):
                if v.text and v.text.strip():
                    texte.setdefault(v.get("lang", "xx")[:2], v.text.strip())
            text = texte.get("de") or next(iter(texte.values()), "")
            if "A3" not in text:
                continue
            a3 += 1
            if not any(o.lower() in text.lower() for o in ASTRA_ORTE):
                continue
            spec = f"{DX}validity/{DX}validityTimeSpecification/"
            beginn = parse_date(rec.findtext(spec + f"{DX}overallStartTime"))
            ende = parse_date(rec.findtext(spec + f"{DX}overallEndTime"))
            if not relevant(beginn, ende, heute):
                continue
            typ = ASTRA_TYPEN.get(rec.get(XSI_TYPE, "").split(":")[-1], "meldung")
            if "baustelle" in text.lower():
                typ = "baustelle"
            elif "stau" in text.lower():
                typ = "stau"
            ort, was, verkehr = astra_text(text)
            out.append({
                "typ": typ,
                "ort": ort,
                "was": was,
                "verkehr": verkehr,
                "von": beginn.isoformat() if beginn else None,
                "bis": ende.isoformat() if ende else None,
                "neu": bool(beginn and beginn > heute),
                "quelle": "ASTRA / Viasuisse",
            })
    # gleiche Abschnitte nur einmal (oft je Richtung/Spur eine Meldung)
    seen, uniq = set(), []
    for m in out:
        key = (m["ort"], m["typ"])
        if key not in seen:
            seen.add(key); uniq.append(m)
    return uniq, f"{total} Meldungen CH, {a3} auf der A3, {len(uniq)} auf eurer Strecke"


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
            "staus": sum(1 for m in meldungen if m["typ"] in ("stau", "unfall")),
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
