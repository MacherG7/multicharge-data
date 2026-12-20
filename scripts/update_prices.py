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


def apply(data, readings, now):
    today = now.strftime("%Y-%m-%d")
    result = copy.deepcopy(data)
    changes = []
    for reading in readings:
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
