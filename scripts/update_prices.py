#!/usr/bin/env python3
"""Gleicht tariffs.json mit den Preisseiten ab. Alles oder nichts.

Aufruf (ab Wurzel des Datenrepos): python3 scripts/update_prices.py [--html anbieter=datei]
"""
import argparse
import copy
import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from readers import READERS

PAGES = {
    "aral": "https://www.aral.de/de/global/retail/pulse/tarife-bezahlmethoden.html",
    "ewe": "https://www.ewe-go.de/ladetarif",
    "ionity": "https://www.ionity.eu/de/abonnements",
}
LOWEST, HIGHEST, MAX_CHANGE = 0.20, 1.50, 0.30
STAMP = "%Y-%m-%dT%H:%M:%SZ"
DAY = "%Y-%m-%d"
# Ein Stichtag darf zwischen zwei Wochenläufen verstrichen sein, ältere Ankündigungen zählen nicht mehr.
LATE_DAYS = 14
# Anbieter, deren Seite künftige Preise nennt.
ANNOUNCING = {"aral"}


def version_for(tariffs, reading, today):
    for tariff in tariffs:
        if tariff["id"] != reading.tariff_id:
            continue
        if reading.valid_from is not None:
            if tariff["validFrom"] == reading.valid_from:
                return tariff
        elif (tariff["validFrom"] or "") <= today <= (tariff["validUntil"] or "9999-12-31"):
            return tariff
    raise ValueError("kein passender Eintrag für %s ab %s" % (reading.tariff_id, reading.valid_from or today))


def day_before(day):
    return (datetime.strptime(day, DAY) - timedelta(days=1)).strftime(DAY)


def drop_withdrawn(tariffs, readings, today):
    """Entfernt künftige Einträge, deren Stichtag nicht mehr auf der Seite steht."""
    dates = {}
    for reading in readings:
        dates.setdefault(reading.tariff_id, set()).add(reading.valid_from)
    changes = []
    for old in [t for t in tariffs if t["providerId"] in ANNOUNCING and (t["validFrom"] or "") > today]:
        seen = dates.get(old["id"], set())
        # Ohne gelesenen aktuellen Preis sagt die Seite nichts über Ankündigungen aus.
        if None not in seen or old["validFrom"] in seen:
            continue
        for tariff in tariffs:
            if tariff["id"] == old["id"] and tariff["validUntil"] == day_before(old["validFrom"]):
                tariff["validUntil"] = old["validUntil"]
        tariffs.remove(old)
        changes.append("%s: Ankündigung zum %s entfernt" % (old["id"], old["validFrom"]))
    return changes


def add_version(tariffs, reading):
    """Teilt den Eintrag, der am Stichtag gilt, und gibt den neuen Teil zurück."""
    base = version_for(tariffs, reading._replace(valid_from=None), reading.valid_from)
    version = copy.deepcopy(base)
    version["validFrom"] = reading.valid_from
    base["validUntil"] = day_before(reading.valid_from)
    tariffs.insert(next(i for i, t in enumerate(tariffs) if t is base) + 1, version)
    return version


def apply(data, readings, now):
    today = now.strftime(DAY)
    result = copy.deepcopy(data)
    changes = drop_withdrawn(result["tariffs"], readings, today)
    known = {(t["id"], t["validFrom"]) for t in result["tariffs"]}
    oldest = datetime.strptime(today, DAY) - timedelta(days=LATE_DAYS)
    # Heutige Preise zuerst, damit ein neuer Eintrag die aktuellen Partnerpreise übernimmt.
    for reading in sorted(readings, key=lambda r: r.valid_from or ""):
        if reading.valid_from and (reading.tariff_id, reading.valid_from) not in known:
            if datetime.strptime(reading.valid_from, DAY) < oldest:
                note = "%s: Stichtag %s liegt zu weit zurück, übersprungen" % (reading.tariff_id, reading.valid_from)
                if note not in changes:
                    changes.append(note)
                continue
            known.add((reading.tariff_id, reading.valid_from))
            tariff = add_version(result["tariffs"], reading)
            changes.append("%s: neuer Eintrag ab %s" % (reading.tariff_id, reading.valid_from))
        else:
            tariff = version_for(result["tariffs"], reading, today)
        key = (reading.network, reading.current, reading.max_kw)
        entry = next((p for p in tariff["prices"] if (p["network"], p["current"], p["maxKW"]) == key), None)
        if entry is None:
            raise ValueError("%s: kein Preisfeld für %s" % (reading.tariff_id, key))
        if not LOWEST <= reading.min <= HIGHEST or abs(reading.min - entry["min"]) > MAX_CHANGE * entry["min"]:
            raise ValueError("%s: unplausibel, %.2f statt %.2f" % (reading.tariff_id, reading.min, entry["min"]))
        if (entry["min"], entry["max"]) != (reading.min, reading.max):
            changes.append("%s %s %s: %.2f -> %.2f" % (reading.tariff_id, reading.network, reading.current,
                                                       entry["min"], reading.min))
            entry["min"], entry["max"] = reading.min, reading.max
        if reading.network == "partner" and reading.valid_from is None:
            # Partnerpreise haben keinen Stichtag und gelten auch für künftige Einträge.
            for later in result["tariffs"]:
                if later["id"] == reading.tariff_id and (later["validFrom"] or "") > today:
                    for p in later["prices"]:
                        if (p["network"], p["current"], p["maxKW"]) == key:
                            p["min"], p["max"] = reading.min, reading.max
        tariff["asOf"] = today
    # Die App übernimmt eine Datei nur, wenn ihr Stempel echt neuer ist.
    previous = datetime.strptime(data["updated"], STAMP).replace(tzinfo=timezone.utc)
    result["updated"] = max(now, previous + timedelta(seconds=1)).strftime(STAMP)
    return result, changes


def run(path, load_page, now):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    readings, errors = [], []
    for provider, read in READERS.items():
        try:
            readings += read(load_page(provider))
        except (OSError, ValueError, IndexError) as error:
            errors.append("%s: %s" % (provider, error))
    if not errors:
        try:
            result, changes = apply(data, readings, now)
        except ValueError as error:
            errors.append(str(error))
    manual = sorted({t["providerId"] for t in data["tariffs"]} - set(READERS))
    if manual:
        print("Von Hand pflegen: " + ", ".join(manual))
    if errors:
        print("Nichts geändert.\n" + "\n".join(errors), file=sys.stderr)
        return 1
    Path(path).write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("\n".join(changes) or "Keine Preisänderung, Preisstand erneuert.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", action="append", default=[], metavar="anbieter=datei")
    local = dict(item.split("=", 1) for item in parser.parse_args().html)

    def load_page(provider):
        if provider in local:
            return Path(local[provider]).read_text(encoding="utf-8")
        request = urllib.request.Request(PAGES[provider], headers={"User-Agent": "Mozilla/5.0 (price-check)"})
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8", errors="replace")

    now = datetime.now(timezone.utc)
    sys.exit(run(Path(__file__).resolve().parent.parent / "tariffs.json", load_page, now))


if __name__ == "__main__":
    main()
