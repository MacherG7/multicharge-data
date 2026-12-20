import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from build_stations import build  # noqa: E402

NOW = "2026-12-20T12:00:00Z"
CSV = (HERE / "fixtures" / "register.csv").read_text(encoding="utf-8-sig")
ENBW = {"id": "enbw", "register": [{"operator": "EnBW mobility+ AG und Co.KG", "displayName": None}]}
ARAL = {"id": "aral", "register": [{"operator": "BP Europa SE", "displayName": "Aral Pulse"}]}


class BuildStationsTests(unittest.TestCase):
    def setUp(self):
        self.result = build(CSV, [ENBW, ARAL], NOW)
        self.by_id = {s["id"]: s for s in self.result["stations"]}

    def test_skips_preamble_and_reads_date(self):
        self.assertEqual(self.result["registerDate"], "2026-12-08")
        self.assertEqual(self.result["updated"], NOW)
        self.assertEqual(self.result["formatVersion"], 1)

    def test_matches_trimmed_operator_exactly(self):
        self.assertEqual(sorted(self.by_id), ["aral-4", "enbw-1"])

    def test_display_name_required_for_aral(self):
        self.assertNotIn("aral-5", self.by_id)

    def test_skips_not_in_operation(self):
        self.assertNotIn("enbw-6", self.by_id)

    def test_skips_row_without_coordinates(self):
        self.assertNotIn("enbw-7", self.by_id)

    def test_merges_same_location(self):
        points = {(p["current"], p["kW"]): p["count"] for p in self.by_id["enbw-1"]["points"]}
        self.assertEqual(points, {("DC", 150.0): 2, ("DC", 50.0): 1})

    def test_dc_detection_and_decimal_comma(self):
        station = self.by_id["enbw-1"]
        self.assertEqual((station["lat"], station["lon"]), (48.100001, 9.200001))
        self.assertEqual(station["street"], "Weg 1")
        self.assertEqual(self.by_id["aral-4"]["points"], [{"current": "AC", "kW": 150.0, "count": 1}])

    def sites(self, *rows):
        header = CSV[CSV.index("Ladeeinrichtungs-ID"):].splitlines()[0]
        names = header.split(";")
        lines = []
        for ident, operator, display, lat in rows:
            values = dict.fromkeys(names, "")
            values.update({"Ladeeinrichtungs-ID": ident, "Betreiber": operator, "Anzeigename (Karte)": display,
                           "Status": "In Betrieb", "Breitengrad": lat, "Längengrad": "9,200000",
                           "Steckertypen1": "DC Fahrzeugkupplung Typ Combo 2 (CCS)", "Nennleistung Stecker1": "150"})
            lines.append(";".join(values[n] for n in names))
        text = "\n".join(["Letzte Aktualisierung vom: 08.12.2026", header] + lines)
        return build(text, [ENBW, ARAL], NOW)["stations"]

    def test_merges_same_provider_within_a_few_metres(self):
        stations = self.sites(("1", "EnBW mobility+ AG und Co.KG", "", "48,100000"),
                              ("2", "EnBW mobility+ AG und Co.KG", "", "48,100045"),
                              ("3", "BP Europa SE", "Aral Pulse", "48,500000"))
        self.assertEqual([s["id"] for s in stations], ["aral-3", "enbw-1"])
        self.assertEqual(stations[1]["points"], [{"current": "DC", "kW": 150.0, "count": 2}])

    def test_keeps_sites_apart_that_are_farther_or_of_another_provider(self):
        stations = self.sites(("1", "EnBW mobility+ AG und Co.KG", "", "48,100000"),
                              ("2", "EnBW mobility+ AG und Co.KG", "", "48,100900"),
                              ("3", "BP Europa SE", "Aral Pulse", "48,100018"))
        self.assertEqual([s["id"] for s in stations], ["aral-3", "enbw-1", "enbw-2"])

    def test_fails_when_provider_has_no_station(self):
        with self.assertRaises(ValueError):
            build(CSV, [ENBW, {"id": "x", "register": [{"operator": "Gibt es nicht", "displayName": None}]}], NOW)


if __name__ == "__main__":
    unittest.main()
