"""Leseregeln je Preisseite. Jede wirft ValueError, wenn ein erwarteter Preis fehlt."""
import re
from collections import namedtuple
from html.parser import HTMLParser

Reading = namedtuple("Reading", "tariff_id network current max_kw min max valid_from")


def segments(html):
    """Sichtbare Textstücke der Seite."""
    class Text(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts, self.skip = [], 0

        def handle_starttag(self, tag, attrs):
            self.skip += tag in ("script", "style")

        def handle_endtag(self, tag):
            self.skip -= tag in ("script", "style")

        def handle_data(self, data):
            if not self.skip and data.strip():
                self.parts.append(" ".join(data.split()))

    parser = Text()
    parser.feed(html)
    return parser.parts


def euro(text):
    match = re.match(r"(\d+)[,.](\d{2}) ?€", text.strip())
    if not match:
        raise ValueError("kein Preis: %r" % text[:40])
    return float("%s.%s" % match.groups())


def find(parts, pattern, start=0, end=None):
    for index in range(start, len(parts) if end is None else end):
        if re.search(pattern, parts[index]):
            return index
    raise ValueError("nicht gefunden: %s" % pattern)


def aral_table(parts, start, end, valid_from):
    head = find(parts, r"^Ladesäulentarif$", start, end)
    if parts[head + 1:head + 3] != ["Klassik-Tarif", "Extra-Tarif"]:
        raise ValueError("Spalten der Aral-Tabelle haben sich geändert")
    rows = [(r"^DC-Ladesäule mit über 50 kW", "DC", None),
            (r"^DC-Ladesäule mit 50 kW", "DC", 50),
            (r"^AC- ?Ladesäule", "AC", None)]
    for pattern, current, max_kw in rows:
        row = find(parts, pattern, head, end)
        # Spalten: ohne Tarif, Klassik, Extra, ADAC
        yield Reading("aral-klassik", "own", current, max_kw, euro(parts[row + 2]), None, valid_from)
        yield Reading("aral-extra", "own", current, max_kw, euro(parts[row + 3]), None, valid_from)


def read_aral(html):
    parts = segments(html)
    partner = find(parts, r"Preise bei Fremdanbietern")
    germany = find(parts, r"^Deutschland$", partner)
    now = find(parts, r"^Preise im deutschen Aral pulse Netzwerk")
    announced = [(i, re.match(r"Neue Ladepreise ab (\d{2})\.(\d{2})\.(\d{4})", parts[i])) for i in range(now, partner)]
    sections = [(now, None)] + [(i, "%s-%s-%s" % m.group(3, 2, 1)) for i, m in announced if m]
    ends = [start for start, _ in sections[1:]] + [partner]
    readings = []
    for (start, valid_from), end in zip(sections, ends):
        readings += aral_table(parts, start, end, valid_from)
    ac, dc = euro(parts[germany + 1]), euro(parts[germany + 2])
    for tariff in ("aral-klassik", "aral-extra"):
        readings.append(Reading(tariff, "partner", "AC", None, ac, None, None))
        readings.append(Reading(tariff, "partner", "DC", None, dc, None, None))
    return readings


def read_ewe(html):
    parts = segments(html)
    own = euro(parts[find(parts, r"^EWE Go-Ladestation") + 1])
    partner = euro(parts[find(parts, r"^Partner-Ladestation") + 1])
    return [Reading("ewe-go", network, current, None, value, None, None)
            for network, value in (("own", own), ("partner", partner)) for current in ("AC", "DC")]


def read_ionity(html):
    heading = re.search(r'class="heading-style-h2">Deutschland</div>', html)
    if not heading:
        raise ValueError("IONITY: Ländereintrag Deutschland fehlt")
    end = html.find('role="listitem"', heading.end())
    block = html[heading.end():end if end != -1 else len(html)]
    readings = []
    for attribute, tariff in (("go", "ionity-app"), ("direct", "ionity-direct"),
                              ("power-monthly", "ionity-power"), ("motion-monthly", "ionity-motion")):
        match = re.search(r'\s%s-kwh-price="parent">([^<]*)<' % attribute, block)
        if not match:
            raise ValueError("IONITY: Preis %s fehlt" % attribute)
        readings.append(Reading(tariff, "own", "DC", None, euro(match[1]), None, None))
    return readings


READERS = {"aral": read_aral, "ewe": read_ewe, "ionity": read_ionity}
