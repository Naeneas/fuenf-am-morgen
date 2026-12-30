"""Neue grosse Baustellen auf Schweizer Nationalstrassen.

Holt die Verkehrsmeldungen des ASTRA via opentransportdata.swiss (braucht OTD_API_KEY)
und schreibt web/data/verkehr.json. Uebrig bleibt nur, was neu UND gross ist.
Den Stau auf dem Arbeitsweg zeigen die Routen-Knoepfe in der App (Google Maps).
"""
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "web" / "data" / "verkehr.json"
UA = {"User-Agent": "fuenf-am-morgen/0.1 (privat)"}

# Stellschrauben
NEU_SEIT_TAGEN = 1      # hat gestern oder heute begonnen ...
VORSCHAU_TAGE = 7       # ... oder beginnt in den naechsten 7 Tagen
MIN_KM = 3.0            # ab dieser Laenge gilt eine Baustelle als gross
MAX_MELDUNGEN = 3


def parse_date(s):
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%d.%m.%Y"):
        try:
            return datetime.strptime(str(s)[:19].rstrip("Z"), fmt.rstrip("Z")).date()
        except ValueError:
            continue
    return None


def ist_neu(beginn, ende, heute):
    if not beginn or (ende and ende < heute):
        return False
    return heute - timedelta(days=NEU_SEIT_TAGEN) <= beginn <= heute + timedelta(days=VORSCHAU_TAGE)


def laenge(was):
    m = re.search(r"([\d.]+) km", was)
    return float(m.group(1)) if m else 0.0


def ist_gesperrt(text):
    """Ganze Strasse zu. Ein gesperrter Fahr- oder Pannenstreifen zaehlt nicht."""
    t = re.sub(r"\w*streifen\s+gesperrt", "", text.lower())
    return "gesperrt" in t or "vollsperrung" in t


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

def astra_text(text):
    """'Freigegeben: A3 Zürich -> Chur zwischen Anschluss X und Anschluss Y Sachlage: ... Verkehrsführung: ...'
    -> ('A3 X – Y', 'Baustelle, 1.0 km', 'auf einen Fahrstreifen verengt')"""
    t = re.sub(r"^\w+:\s*", "", text.strip())
    st = re.search(r"\bA\d+[a-z]?\b", t)
    strasse = st.group(0) if st else ""
    m = re.search(r"zwischen (.+?) und (.+?)(?= Sachlage:|$)", t)
    strip = lambda x: re.sub(r"^(Anschluss|Autobahndreieck|Autobahnkreuz|Verzweigung|Verzweigung)\s+", "", x.strip())
    if m:
        a, b = strip(strip(m.group(1))), strip(strip(m.group(2)))
        ort = f"{strasse} {min(a, b)} – {max(a, b)}".strip()
    else:
        ort = strasse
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
        raise RuntimeError("OTD_API_KEY fehlt")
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

    out, total, baustellen, neue = [], 0, 0, 0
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
            if "baustelle" not in text.lower():
                continue
            baustellen += 1
            spec = f"{DX}validity/{DX}validityTimeSpecification/"
            beginn = parse_date(rec.findtext(spec + f"{DX}overallStartTime"))
            ende = parse_date(rec.findtext(spec + f"{DX}overallEndTime"))
            if not ist_neu(beginn, ende, heute):
                continue
            neue += 1
            ort, was, verkehr = astra_text(text)
            km = laenge(was)
            zu = ist_gesperrt(text)
            if not ort or not (zu or km >= MIN_KM):
                continue
            out.append({
                "ort": ort, "was": was, "verkehr": verkehr, "km": km, "gesperrt": zu,
                "von": beginn.isoformat(), "bis": ende.isoformat() if ende else None,
                "quelle": "ASTRA / Viasuisse",
            })
    # gleiche Abschnitte nur einmal (oft je Richtung/Spur eine Meldung), Sperrungen und lange zuerst
    out.sort(key=lambda m: (not m["gesperrt"], -m["km"]))
    seen, uniq = set(), []
    for m in out:
        if m["ort"] not in seen:
            seen.add(m["ort"]); uniq.append(m)
    info = f"{total} Meldungen CH, {baustellen} Baustellen, {neue} neu, {len(uniq)} davon gross"
    return uniq[:MAX_MELDUNGEN], info


def main():
    heute = datetime.now(timezone.utc).astimezone().date()
    try:
        meldungen, info = astra_meldungen(heute)
        quelle = {"ok": True, "info": info}
    except Exception as e:
        meldungen, quelle = [], {"ok": False, "fehler": str(e)[:300]}
    OUT.write_text(json.dumps({
        "stand": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "meldungen": meldungen,
        "quellen": {"astra": quelle},
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(quelle, ensure_ascii=False))
    if not quelle["ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
