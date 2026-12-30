"""Themen-Meldungen: pro Thema genau eine Meldung, zusammengefasst von Claude.

Ablauf pro Thema:
  1. RSS-Feeds der Quellen holen (nur letzte ~30 Stunden), ohne KI vorsortieren
  2. Haiku waehlt aus Titeln+Anrissen die wichtigste Geschichte und die
     Artikel anderer Quellen, die dieselbe Geschichte erzaehlen
  3. Sonnet schreibt die Zusammenfassung, nur aus diesen Texten
Schreibt web/data/themen.json und haengt den Token-Verbrauch an web/data/tokens.json.
"""
import email.utils
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "web" / "data"
UA = {"User-Agent": "Mozilla/5.0 (fuenf-am-morgen; privat)"}

MODELL_AUSWAHL = "claude-haiku-5-5"
MODELL_TEXT = "claude-sonnet-5-5"
MAX_KANDIDATEN = 80
VERLAUF_TAGE = 7  # so lange kommt dieselbe Geschichte nicht nochmals

THEMEN = {
    "wirtschaft_ch": {
        "name": "Wirtschaft Schweiz",
        "stunden": 30,
        "feeds": {
            "SRF": "https://www.srf.ch/news/bnf/rss/1926",
            "NZZ": "https://www.nzz.ch/wirtschaft.rss",
            "SRF Schweiz": "https://www.srf.ch/news/bnf/rss/1890",
            "NZZ Schweiz": "https://www.nzz.ch/schweiz.rss",
            "Tages-Anzeiger": "https://www.tagesanzeiger.ch/rss.html",
            "Tages-Anzeiger Wirtschaft": "https://partner-feeds.publishing.tamedia.ch/rss/tagesanzeiger/wirtschaft",
            "cash": "https://www.cash.ch/feeds/latest/news",
            "Blick": "https://www.blick.ch/wirtschaft/rss.xml",
        },
        "auswahl": (
            "Thema: Wirtschaft Schweiz. Wähle die Meldung, die für einen Haushalt in der "
            "Schweiz am relevantesten ist (Konjunktur, Arbeitsmarkt, Preise, Zinsen, Franken, "
            "grosse Schweizer Firmen, Handel). Negative Meldungen sind erlaubt, aber keine "
            "Skandal- oder Boulevardgeschichten, kein Börsen-Tagesrauschen. Keine Politik ohne klaren "
            "Wirtschaftsbezug. Die Meldung muss direkt die Schweiz betreffen, reine Weltwirtschaft gehört NICHT hierher."
        ),
        "ton": "sachlich, auch bei schlechten Nachrichten ruhig und ohne Drama",
    },
    "wirtschaft_global": {
        "name": "Wirtschaft global",
        "stunden": 30,
        "feeds": {
            "BBC": "https://feeds.bbci.co.uk/news/business/rss.xml",
            "FT": "https://www.ft.com/rss/home/international",
            "Handelsblatt": "https://www.handelsblatt.com/contentexport/feed/wirtschaft",
            "Spiegel": "https://www.spiegel.de/wirtschaft/index.rss",
            "NZZ": "https://www.nzz.ch/wirtschaft.rss",
        },
        "auswahl": (
            "Thema: Weltwirtschaft. Wähle die wichtigste internationale Wirtschaftsmeldung "
            "(Notenbanken, Handel, Konjunktur grosser Volkswirtschaften, Energie, grosse Konzerne). "
            "Meldungen nur über die Schweiz gehören NICHT hierher. Negative Meldungen sind erlaubt, "
            "aber keine Börsen-Tagesrauschen, keine Skandale, keine reinen Personalien."
        ),
        "ton": "sachlich, auch bei schlechten Nachrichten ruhig und ohne Drama",
    },
    "tierwelt": {
        "name": "Tierwelt",
        "stunden": 96,
        "positiv": True,
        "fakten": "tiere",
        "min_quellen": 1,  # bei Tieren reicht eine gute Quelle
        "feeds": {
            "Mongabay": "https://news.mongabay.com/feed/?post_type=post&feedtype=bulletpoints&topic=wildlife",
            "BBC": "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml",
            "Spiegel": "https://www.spiegel.de/wissenschaft/index.rss",
            "Good News Network": "https://www.goodnewsnetwork.org/category/news/animals/feed/",
            "Phys.org": "https://phys.org/rss-feed/biology-news/plants-animals/",
        },
        "auswahl": (
            "Thema: Tierwelt. Wähle eine POSITIVE oder faszinierende Meldung über Tiere: "
            "Entdeckungen, Wiederansiedlung, Bestände, die sich erholen, erstaunliches Verhalten, "
            "erfolgreicher Artenschutz. KEINE Meldungen über Tierquälerei, Wilderei, Massensterben, "
            "Seuchen oder Aussterben. Es muss wirklich um Tiere gehen."
        ),
        "ton": "warm und neugierig, aber nicht kitschig oder blumig",
    },
    "sport": {
        "name": "Sport",
        "stunden": 30,
        "positiv": True,
        "fakten": "sport",
        "feeds": {
            "SRF Sport": "https://www.srf.ch/sport/bnf/rss/718",
            "NZZ": "https://www.nzz.ch/sport.rss",
            "BBC Sport": "https://feeds.bbci.co.uk/sport/rss.xml",
            "Tages-Anzeiger": "https://www.tagesanzeiger.ch/rss.html",
        },
        "auswahl": (
            "Thema: Sport. Wähle eine POSITIVE Meldung, am liebsten mit Schweizer Beteiligung: "
            "Siege, Podestplätze, Rekorde, starke Comebacks, schöne Geschichten. "
            "KEINE Verletzungen, Doping, Gewalt, Skandale, Transfergerüchte oder Trainerentlassungen."
        ),
        "ton": "locker und mit etwas Freude, aber ohne Superlative und ohne Pathos",
    },
}

# Teil-Feeds desselben Mediums zaehlen als EINE Quelle
QUELLE_NAME = {"SRF Schweiz": "SRF", "SRF Sport": "SRF", "NZZ Schweiz": "NZZ",
                "Tages-Anzeiger Wirtschaft": "Tages-Anzeiger", "BBC Sport": "BBC"}

SCHREIBSTIL = (
    "Schreib auf Deutsch in Schweizer Rechtschreibung (ss statt ß), locker aber nicht flapsig, "
    "kurze klare Sätze, keine Floskeln, keine Ausrufezeichen, kein Clickbait. "
    "Quellen können englisch sein, du schreibst immer deutsch."
)


# ---------- RSS ----------

def get(url, timeout=30):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def clean(text):
    text = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    return re.sub(r"\s+", " ", text).strip()


def parse_time(s):
    if not s:
        return None
    try:
        return email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def feed_items(quelle, url, seit):
    root = ET.fromstring(get(url))
    items = []
    for it in root.iter():
        tag = it.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        f = {}
        for c in it:
            f.setdefault(c.tag.split("}")[-1], c)

        def txt(*names):
            for n in names:
                if n in f and f[n].text:
                    return f[n].text
            return ""

        titel = clean(txt("title"))
        link = txt("link").strip() or (f["link"].get("href", "") if "link" in f else "")
        teaser = clean(txt("description", "summary", "content"))
        zeit = parse_time(txt("pubDate", "published", "updated"))
        if not titel or not link:
            continue
        if zeit and zeit.tzinfo and zeit < seit:
            continue
        items.append({"quelle": QUELLE_NAME.get(quelle, quelle), "titel": titel, "teaser": teaser[:400], "link": link})
    return items


# ---------- Claude ----------

class Claude:
    def __init__(self, key):
        self.key = key
        self.verbrauch = []

    def ask(self, modell, system, prompt, max_tokens):
        body = json.dumps({
            "model": modell,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
        }).encode()
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, method="POST", headers={
            "x-api-key": self.key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        })
        with urllib.request.urlopen(req, timeout=120) as r:
            res = json.loads(r.read())
        u = res.get("usage", {})
        self.verbrauch.append({"modell": modell, "in": u.get("input_tokens", 0), "out": u.get("output_tokens", 0)})
        text = "".join(b.get("text", "") for b in res.get("content", []) if b.get("type") == "text")
        start = text.find("{")
        if start < 0:
            typen = [b.get("type") for b in res.get("content", [])]
            raise ValueError(f"Keine JSON-Antwort (stop={res.get('stop_reason')}, blocks={typen}): {text[:200]}")
        # nur das erste JSON-Objekt lesen, Text danach ignorieren
        return json.JSONDecoder().raw_decode(text[start:])[0]


def thema_bauen(claude, tid, cfg, jetzt, schon=()):
    """schon: Meldungen der letzten Tage und die heutigen anderer Themen."""
    seit = jetzt - timedelta(hours=cfg.get("stunden", 30))
    kandidaten, fehler = [], {}
    for quelle, url in cfg["feeds"].items():
        try:
            kandidaten += feed_items(quelle, url, seit)
        except Exception as e:
            fehler[quelle] = str(e)[:150]

    # doppelte Links/Titel raus, ohne KI
    seen, uniq = {l.split("?")[0] for s in schon for l in s["links"]}, []
    for k in kandidaten:
        key = k["link"].split("?")[0]
        if key not in seen and k["titel"].lower() not in seen:
            seen.update([key, k["titel"].lower()])
            uniq.append(k)
    # abwechselnd aus jeder Quelle nehmen, damit keine Quelle beim Kuerzen rausfaellt
    nach_quelle = {}
    for k in uniq:
        nach_quelle.setdefault(k["quelle"], []).append(k)
    gemischt = []
    while any(nach_quelle.values()):
        for q in list(nach_quelle):
            if nach_quelle[q]:
                gemischt.append(nach_quelle[q].pop(0))
    kandidaten = gemischt[:MAX_KANDIDATEN]
    if not kandidaten:
        if cfg.get("fakten"):
            return fakt(tid, cfg, jetzt)
        raise RuntimeError(f"keine Artikel gefunden {fehler}")

    hatten_wir = "".join(f"- {s['titel']}\n" for s in schon)
    if hatten_wir:
        hatten_wir = ("Diese Geschichten hatten wir schon. Nimm sie NICHT nochmals, auch nicht aus "
                      f"einem anderen Blickwinkel:\n{hatten_wir}\n")
    liste = "\n".join(f"[{i}] {k['quelle']} | {k['titel']} | {k['teaser'][:200]}" for i, k in enumerate(kandidaten))
    wahl = claude.ask(
        MODELL_AUSWAHL,
        "Du bist eine sorgfältige Nachrichtenredaktion für eine ruhige Morgen-App mit genau einer Meldung pro Thema.",
        f"{cfg['auswahl']}\n\n{hatten_wir}"
        "Bilde Gruppen von Artikeln, die über GENAU dasselbe Ereignis berichten (nicht nur dasselbe Thema). "
        "Gib die bis zu 6 besten Gruppen zurück, die die Bedingungen erfüllen, sortiert nach Relevanz, die beste zuerst. "
        "Eine Gruppe darf auch nur einen Artikel haben.\n\n"
        f"Artikel:\n{liste}\n\n"
        'Antworte nur mit JSON: {"gruppen": [[4, 9, 12], [2], [7, 15]]}'
        + (' Wenn KEIN Artikel passt: {"gruppen": []}' if cfg.get("positiv") else ""),
        max_tokens=5000,
    )
    gruppen = []
    for g in wahl.get("gruppen", []):
        arts = [kandidaten[i] for i in g if isinstance(i, int) and 0 <= i < len(kandidaten)]
        # pro Medium nur ein Artikel
        eindeutig, medien = [], set()
        for a in arts:
            if a["quelle"] not in medien:
                medien.add(a["quelle"]); eindeutig.append(a)
        if eindeutig:
            gruppen.append(eindeutig)

    # Regel: mindestens zwei unabhaengige Medien (Tierwelt: eins reicht)
    bestaetigt = [g for g in gruppen if len(g) >= cfg.get("min_quellen", 2)]
    if not bestaetigt:
        if cfg.get("fakten"):
            return fakt(tid, cfg, jetzt)
        return {
            "id": tid, "name": cfg["name"], "leer": True,
            "titel": "Heute nichts doppelt Bestätigtes",
            "kurz": "Keine Meldung wurde von zwei unabhängigen Quellen bestätigt. Darum lassen wir das Thema heute aus.",
            "punkte": [], "einordnung": "", "zahl": None, "quellen": [], "bestaetigt": 0, "feed_fehler": fehler,
        }
    return schreiben(claude, tid, cfg, bestaetigt, fehler, jetzt)


def schreiben(claude, tid, cfg, gruppen, fehler, jetzt):
    """Schreibt die Zusammenfassung. Sagt das Modell, die Artikel meinen nicht
    dasselbe Ereignis, wird die naechste Gruppe probiert."""
    for artikel in gruppen[:3]:
        ergebnis = zusammenfassen(claude, tid, cfg, artikel, fehler)
        if ergebnis:
            return ergebnis
    if cfg.get("fakten"):
        return fakt(tid, cfg, jetzt)
    raise RuntimeError("keine Gruppe mit bestätigtem gleichem Ereignis")


def zusammenfassen(claude, tid, cfg, artikel, fehler):
    quellen_anzahl = len(artikel)

    texte = "\n\n".join(f"Quelle: {a['quelle']}\nTitel: {a['titel']}\nText: {a['teaser']}" for a in artikel)
    m = claude.ask(
        MODELL_TEXT,
        f"Du fasst Nachrichten für zwei Erwachsene zusammen, die genug haben von Negativ-Schlagzeilen. {SCHREIBSTIL} "
        f"Ton: {cfg['ton']}. Verwende AUSSCHLIESSLICH Fakten aus den gegebenen Texten. Erfinde keine Zahlen, "
        "Namen oder Zitate. Wenn etwas unklar ist, lass es weg.",
        f"Fasse diese Meldung zusammen.\n\n{texte}\n\n"
        "Antworte nur mit JSON:\n"
        '{"titel": "max. 7 Wörter", "kurz": "1-2 Sätze fürs Lesen auf einen Blick", '
        '"punkte": ["bis zu 3 kurze Punkte, nur wenn die Texte genug hergeben"], '
        '"einordnung": "2-3 Sätze: Was heisst das für Leute in der Schweiz? Leer lassen, wenn die Texte das nicht hergeben", '
        '"zahl": {"wert": "", "label": ""}, '
        '"gleiches_ereignis": true}\n'
        '"gleiches_ereignis": false, wenn die Artikel NICHT über dasselbe konkrete Ereignis berichten.\n'
        'Bei "zahl" nur eine Kennzahl, die wörtlich in den Texten steht, sonst beide Felder leer.',
        max_tokens=5000,
    )
    if m.get("gleiches_ereignis") is False:
        return None
    return {
        "id": tid,
        "name": cfg["name"],
        "titel": m.get("titel", ""),
        "kurz": m.get("kurz", ""),
        "punkte": [p for p in m.get("punkte", []) if p][:3],
        "einordnung": m.get("einordnung", ""),
        "zahl": m.get("zahl") if (m.get("zahl") or {}).get("wert") else None,
        "quellen": [{"name": a["quelle"], "titel": a["titel"], "link": a["link"]} for a in artikel],
        "bestaetigt": quellen_anzahl,
        "feed_fehler": fehler,
    }


def fakt(tid, cfg, jetzt):
    """Fallback ohne KI: ein geprüfter Fakt aus fakten.json, rotiert nach Tag."""
    alle = json.loads((Path(__file__).resolve().parent / "fakten.json").read_text(encoding="utf-8"))[cfg["fakten"]]
    f = alle[jetzt.timetuple().tm_yday % len(alle)]
    such = "https://de.wikipedia.org/w/index.php?search=" + urllib.parse.quote(f["stichwort"])
    return {
        "id": tid, "name": cfg["name"], "fakt": True,
        "titel": f["titel"], "kurz": f["text"], "punkte": [], "einordnung": "", "zahl": None,
        "quellen": [{"name": "Wikipedia", "titel": f["stichwort"], "link": such}],
        "bestaetigt": 0, "feed_fehler": {},
    }


def verlauf_laden(heute):
    """Meldungen der letzten Tage. Heutige zaehlen nicht, damit ein zweiter Lauf
    am selben Tag dieselbe Meldung wieder bringen darf."""
    p = DATA / "verlauf.json"
    alle = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    ab = (heute - timedelta(days=VERLAUF_TAGE)).isoformat()
    return [v for v in alle if ab <= v["tag"] < heute.isoformat()]


def main():
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        print("ANTHROPIC_API_KEY fehlt, Themen übersprungen")
        return
    jetzt = datetime.now(timezone.utc)
    claude = Claude(key)
    themen, protokoll = [], {}
    heute = jetzt.date()
    verlauf = verlauf_laden(heute)
    for tid, cfg in THEMEN.items():
        try:
            t = thema_bauen(claude, tid, cfg, jetzt, verlauf)
            themen.append(t)
            if not t.get("leer") and not t.get("fakt"):
                verlauf.append({"tag": heute.isoformat(), "thema": tid, "titel": t["titel"],
                                "links": [q["link"] for q in t["quellen"]]})
            protokoll[tid] = "ok"
        except Exception as e:
            protokoll[tid] = f"fehler: {str(e)[:200]}"

    if themen:
        (DATA / "themen.json").write_text(json.dumps(
            {"stand": jetzt.isoformat(timespec="minutes"), "themen": themen},
            ensure_ascii=False, indent=2), encoding="utf-8")

    (DATA / "verlauf.json").write_text(json.dumps(verlauf, ensure_ascii=False, indent=1), encoding="utf-8")

    # Token-Protokoll: ein Eintrag pro Lauf, letzte 60 Laeufe behalten
    log_path = DATA / "tokens.json"
    log = json.loads(log_path.read_text()) if log_path.exists() else []
    log.append({
        "zeit": jetzt.isoformat(timespec="minutes"),
        "aufrufe": len(claude.verbrauch),
        "input": sum(v["in"] for v in claude.verbrauch),
        "output": sum(v["out"] for v in claude.verbrauch),
        "details": claude.verbrauch,
        "themen": protokoll,
    })
    log_path.write_text(json.dumps(log[-60:], ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(protokoll, ensure_ascii=False))
    if not themen:
        sys.exit(1)


if __name__ == "__main__":
    main()
