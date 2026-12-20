#!/usr/bin/env python3
"""Erzeugt stations.json aus dem Ladesäulenregister der Bundesnetzagentur.

Aufruf: build_stations.py <register.csv> <providers.json> <stations.json>
"""
import csv
import io
import json
import math
import re
import sys
from datetime import datetime, timezone

HEADER_START = "Ladeeinrichtungs-ID"
MERGE_METRES = 25


def number(text):
    try:
        return float((text or "").strip().replace(",", "."))
    except ValueError:
        return None


def provider_for(row, providers):
    operator = (row.get("Betreiber") or "").strip()
    display = (row.get("Anzeigename (Karte)") or "").strip()
    for provider in providers:
        for name in provider["register"]:
            if operator == name["operator"] and name.get("displayName") in (None, display):
                return provider["id"]
    return None


def charge_points(row):
    fallback = number(row.get("Nennleistung Ladeeinrichtung [kW]"))
    for index in range(1, 7):
        plug = (row.get("Steckertypen%d" % index) or "").strip()
        if not plug:
            continue
        powers = [number(p) for p in (row.get("Nennleistung Stecker%d" % index) or "").split(";")]
        power = max([p for p in powers if p], default=fallback)
        if power:
            dc = any(part.strip().startswith("DC") for part in plug.split(";"))
            yield ("DC" if dc else "AC", power)


def metres(a, b):
    north = (a["lat"] - b["lat"]) * 111320
    east = (a["lon"] - b["lon"]) * 111320 * math.cos(math.radians(a["lat"]))
    return math.hypot(north, east)


def merge_close(sites):
    """Fasst Einträge eines Anbieters zusammen, die wenige Meter auseinanderliegen."""
    grid, merged = {}, []
    for site in sorted(sites, key=lambda s: min(s["ids"])):
        # Rasterzellen von rund 100 m; Nachbarn reichen für MERGE_METRES.
        row, column = int(site["lat"] * 1000), int(site["lon"] * 1000)
        nearby = (other for r in (row - 1, row, row + 1) for c in (column - 1, column, column + 1)
                  for other in grid.get((site["provider"], r, c), []))
        target = next((other for other in nearby if metres(site, other) <= MERGE_METRES), None)
        if target is None:
            grid.setdefault((site["provider"], row, column), []).append(site)
            merged.append(site)
        else:
            target["ids"] += site["ids"]
            for point, count in site["points"].items():
                target["points"][point] = target["points"].get(point, 0) + count
    return merged


def build(csv_text, providers, now):
    date = re.search(r"Letzte Aktualisierung vom: (\d{2})\.(\d{2})\.(\d{4})", csv_text)
    lines = csv_text.lstrip("\ufeff")
    start = re.search("^" + HEADER_START, lines, re.MULTILINE)
    if not date or not start:
        raise ValueError("Datei sieht nicht wie das Ladesäulenregister aus")
    sites = {}
    for row in csv.DictReader(io.StringIO(lines[start.start():]), delimiter=";"):
        if (row.get("Status") or "").strip() != "In Betrieb":
            continue
        provider = provider_for(row, providers)
        lat, lon = number(row.get("Breitengrad")), number(row.get("Längengrad"))
        if not provider or lat is None or lon is None:
            continue
        key = (provider, round(lat, 5), round(lon, 5))
        ident = int(row[HEADER_START])
        site = sites.get(key)
        if site is None:
            street = "%s %s" % ((row.get("Straße") or "").strip(), (row.get("Hausnummer") or "").strip())
            site = sites[key] = {"provider": provider, "ids": [], "street": street.strip(),
                                 "zip": (row.get("Postleitzahl") or "").strip(),
                                 "city": (row.get("Ort") or "").strip(),
                                 "lat": lat, "lon": lon, "points": {}}
        site["ids"].append(ident)
        for point in charge_points(row):
            site["points"][point] = site["points"].get(point, 0) + 1
    missing = [p["id"] for p in providers if not any(key[0] == p["id"] for key in sites)]
    if missing:
        raise ValueError("Keine Station für: " + ", ".join(missing))
    stations = []
    for site in merge_close(sites.values()):
        provider = site.pop("provider")
        points = [{"current": c, "kW": kw, "count": n} for (c, kw), n in sorted(site.pop("points").items())]
        ident = "%s-%d" % (provider, min(site.pop("ids")))
        stations.append(dict(id=ident, providerId=provider, points=points, **site))
    stations.sort(key=lambda s: s["id"])
    return {"formatVersion": 1, "updated": now,
            "registerDate": "%s-%s-%s" % (date[3], date[2], date[1]), "stations": stations}


def main(register, providers_path, output):
    with open(register, encoding="utf-8-sig") as handle:
        text = handle.read()
    with open(providers_path, encoding="utf-8") as handle:
        providers = json.load(handle)["providers"]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    result = build(text, providers, now)
    with open(output, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, separators=(",", ":"))
    for provider in providers:
        count = sum(s["providerId"] == provider["id"] for s in result["stations"])
        print("%s: %d Stationen" % (provider["id"], count))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
