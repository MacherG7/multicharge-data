import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import update_prices  # noqa: E402
from readers import READERS, Reading  # noqa: E402


def page(name):
    return (HERE / "fixtures" / (name + ".html")).read_text(encoding="utf-8")


TARIFFS = json.loads((HERE / "fixtures" / "tariffs.json").read_text(encoding="utf-8"))
TODAY = "2026-12-28"
NOW = datetime(2026, 12, 28, 5, 0, 0, tzinfo=timezone.utc)
STAMP = "2026-12-28T05:00:00Z"


def price(data, tariff, current="DC", network="own", max_kw=None, valid_from=None):
    for t in data["tariffs"]:
        if t["id"] == tariff and t["validFrom"] == valid_from:
            for p in t["prices"]:
                if (p["network"], p["current"], p["maxKW"]) == (network, current, max_kw):
                    return p["min"]
    raise AssertionError("nicht gefunden")


class ReaderTests(unittest.TestCase):
    def test_aral_reads_current_future_and_partner(self):
        found = {(r.tariff_id, r.network, r.current, r.max_kw, r.valid_from): r.min for r in READERS["aral"](page("aral"))}
        self.assertEqual(found[("aral-klassik", "own", "DC", None, None)], 0.62)
        self.assertEqual(found[("aral-extra", "own", "DC", 50, None)], 0.46)
        self.assertEqual(found[("aral-klassik", "own", "AC", None, None)], 0.47)
        self.assertEqual(found[("aral-klassik", "own", "DC", None, "2027-01-01")], 0.59)
        self.assertEqual(found[("aral-extra", "partner", "DC", None, None)], 0.79)

    def test_aral_reads_every_announcement(self):
        html = page("aral")
        start, end = html.index("<h2>Neue Ladepreise"), html.index("<h3>")
        second = html[start:end].replace("01.01.2027", "01.03.2027").replace("0,59", "0,57")
        found = {(r.tariff_id, r.current, r.max_kw, r.valid_from): r.min
                 for r in READERS["aral"](html[:end] + second + html[end:])}
        self.assertEqual(found[("aral-klassik", "DC", None, "2027-01-01")], 0.59)
        self.assertEqual(found[("aral-klassik", "DC", None, "2027-03-01")], 0.57)

    def test_ewe(self):
        found = {(r.network, r.current): r.min for r in READERS["ewe"](page("ewe"))}
        self.assertEqual(found, {("own", "AC"): 0.52, ("own", "DC"): 0.52, ("partner", "AC"): 0.62, ("partner", "DC"): 0.62})

    def test_ionity_reads_only_germany(self):
        found = {r.tariff_id: r.min for r in READERS["ionity"](page("ionity"))}
        self.assertEqual(found, {"ionity-app": 0.68, "ionity-direct": 0.72, "ionity-power": 0.41, "ionity-motion": 0.51})

    def test_missing_value_raises(self):
        for name in ("aral", "ewe", "ionity"):
            with self.assertRaises(ValueError, msg=name):
                READERS[name]("<html><body>Wartungsarbeiten</body></html>")

    def test_swapped_columns_raise(self):
        with self.assertRaises(ValueError):
            READERS["aral"](page("aral").replace("<td>Klassik-Tarif</td><td>Extra-Tarif</td>", "<td>Extra-Tarif</td><td>Klassik-Tarif</td>"))


class ApplyTests(unittest.TestCase):
    def reading(self, value, tariff="enbw-m", valid_from=None):
        return Reading(tariff, "own", "DC", None, value, None, valid_from)

    def test_implausible_low_price_rejected(self):
        with self.assertRaises(ValueError):
            update_prices.apply(TARIFFS, [self.reading(0.10)], NOW)

    def test_big_jump_rejected(self):
        with self.assertRaises(ValueError):
            update_prices.apply(TARIFFS, [self.reading(0.80)], NOW)

    def test_unchanged_prices_only_move_as_of(self):
        result, changes = update_prices.apply(TARIFFS, [self.reading(0.44)], NOW)
        self.assertEqual(changes, [])
        by_id = {t["id"]: t for t in result["tariffs"]}
        self.assertEqual(by_id["enbw-m"]["asOf"], TODAY)
        self.assertEqual(by_id["enbw-s"]["asOf"], "2026-12-15")
        self.assertEqual(result["updated"], STAMP)

    def test_future_reading_leaves_current_price(self):
        result, _ = update_prices.apply(TARIFFS, READERS["aral"](page("aral")), NOW)
        self.assertEqual(price(result, "aral-klassik"), 0.62)
        self.assertEqual(price(result, "aral-klassik", valid_from="2027-01-01"), 0.59)

    def announced(self, date="01.06.2027", factor=None):
        html = page("aral").replace("Neue Ladepreise ab 01.01.2027", "Neue Ladepreise ab " + date)
        if factor:
            html = html.replace("0,59 €/kWh</td><td>0,51", factor + " €/kWh</td><td>0,51")
        # Ab Januar gelten die Preise der zweiten Tabelle, die erste zeigt dann dieselben.
        head, tail = html.split("<h2>Neue Ladepreise", 1)
        for old, new in (("0,62", "0,59"), ("0,54", "0,51"), ("0,52 €/kWh</td><td>0,46", "0,49 €/kWh</td><td>0,43"),
                         ("0,47", "0,44"), ("0,41", "0,38")):
            head = head.replace(old, new)
        return READERS["aral"](head + "<h2>Neue Ladepreise" + tail)

    def versions(self, data, tariff):
        return [(t["validFrom"], t["validUntil"]) for t in data["tariffs"] if t["id"] == tariff]

    FEBRUARY = datetime(2027, 2, 1, 5, 0, 0, tzinfo=timezone.utc)

    def test_announced_date_creates_new_version(self):
        result, changes = update_prices.apply(TARIFFS, self.announced(factor="0,57"), self.FEBRUARY)
        for tariff in ("aral-klassik", "aral-extra"):
            self.assertEqual(self.versions(result, tariff),
                             [(None, "2026-12-31"), ("2027-01-01", "2027-05-31"), ("2027-06-01", None)])
        self.assertEqual(price(result, "aral-klassik", valid_from="2027-01-01"), 0.59)
        self.assertEqual(price(result, "aral-klassik", valid_from="2027-06-01"), 0.57)
        new = [t for t in result["tariffs"] if t["id"] == "aral-klassik"][-1]
        self.assertEqual(new["asOf"], "2027-02-01")
        self.assertEqual(new["blocking"], TARIFFS["tariffs"][3]["blocking"])
        self.assertIn("aral-klassik: neuer Eintrag ab 2027-06-01", changes)

    def test_new_version_is_created_only_once(self):
        first, _ = update_prices.apply(TARIFFS, self.announced(), self.FEBRUARY)
        second, changes = update_prices.apply(first, self.announced(), self.FEBRUARY)
        self.assertEqual(changes, [])
        self.assertEqual(second["tariffs"], first["tariffs"])

    def test_new_version_before_existing_one_ends_the_day_before_it(self):
        result, _ = update_prices.apply(
            TARIFFS, READERS["aral"](page("aral"))
            + [r._replace(valid_from="2026-12-30") for r in READERS["aral"](page("aral")) if r.valid_from], NOW)
        self.assertEqual(self.versions(result, "aral-klassik"),
                         [(None, "2026-12-29"), ("2026-12-30", "2026-12-31"), ("2027-01-01", None)])

    def test_partner_change_reaches_announced_versions(self):
        readings = [r._replace(min=0.75) if r.network == "partner" and r.current == "DC" else r
                    for r in self.announced()]
        result, _ = update_prices.apply(TARIFFS, readings, self.FEBRUARY)
        self.assertEqual(price(result, "aral-klassik", network="partner", valid_from="2027-06-01"), 0.75)

    def test_later_partner_change_reaches_existing_future_version(self):
        first, _ = update_prices.apply(TARIFFS, self.announced(), self.FEBRUARY)
        readings = [r._replace(min=0.85) if r.network == "partner" and r.current == "DC" else r
                    for r in self.announced()]
        result, _ = update_prices.apply(first, readings, self.FEBRUARY)
        for start in ("2027-01-01", "2027-06-01"):
            self.assertEqual(price(result, "aral-klassik", network="partner", valid_from=start), 0.85)

    def test_postponed_announcement_replaces_old_date(self):
        first, _ = update_prices.apply(TARIFFS, self.announced(factor="0,57"), self.FEBRUARY)
        result, changes = update_prices.apply(first, self.announced("01.07.2027", "0,57"), self.FEBRUARY)
        self.assertEqual(self.versions(result, "aral-klassik"),
                         [(None, "2026-12-31"), ("2027-01-01", "2027-06-30"), ("2027-07-01", None)])
        self.assertIn("aral-klassik: Ankündigung zum 2027-06-01 entfernt", changes)

    def test_withdrawn_announcement_is_removed(self):
        first, _ = update_prices.apply(TARIFFS, self.announced(factor="0,57"), self.FEBRUARY)
        result, _ = update_prices.apply(first, [r for r in self.announced() if not r.valid_from], self.FEBRUARY)
        self.assertEqual(self.versions(result, "aral-klassik"), [(None, "2026-12-31"), ("2027-01-01", None)])

    def test_future_versions_of_other_providers_are_kept(self):
        data = copy.deepcopy(TARIFFS)
        ewe = next(t for t in data["tariffs"] if t["id"] == "ewe-go")
        later = dict(copy.deepcopy(ewe), validFrom="2027-03-01")
        ewe["validUntil"] = "2027-02-28"
        data["tariffs"].append(later)
        result, _ = update_prices.apply(data, READERS["ewe"](page("ewe")), NOW)
        self.assertEqual(self.versions(result, "ewe-go"), [(None, "2027-02-28"), ("2027-03-01", None)])

    def test_long_passed_unknown_date_is_skipped(self):
        result, changes = update_prices.apply(TARIFFS, [self.reading(0.59, "aral-klassik", "2026-06-01")], NOW)
        self.assertEqual(self.versions(result, "aral-klassik"), self.versions(TARIFFS, "aral-klassik"))
        self.assertEqual(changes, ["aral-klassik: Stichtag 2026-06-01 liegt zu weit zurück, übersprungen"])

    def test_invalid_date_rejected(self):
        with self.assertRaises(ValueError):
            update_prices.apply(TARIFFS, [self.reading(0.59, "aral-klassik", "2027-02-30")], NOW)

    def test_date_passed_since_last_weekly_run_is_still_accepted(self):
        result, _ = update_prices.apply(TARIFFS, self.announced("28.01.2027", "0,57"), self.FEBRUARY)
        self.assertEqual(self.versions(result, "aral-klassik")[1:], [("2027-01-01", "2027-01-27"), ("2027-01-28", None)])
        self.assertEqual(price(result, "aral-klassik", valid_from="2027-01-28"), 0.57)

    def test_implausible_announced_price_rejected(self):
        with self.assertRaises(ValueError):
            update_prices.apply(TARIFFS, [self.reading(0.99, "aral-klassik", "2027-06-01")], NOW)

    def test_updated_is_newer_than_previous_even_on_same_day(self):
        data = copy.deepcopy(TARIFFS)
        data["updated"] = "2026-12-28T10:00:00Z"
        result, _ = update_prices.apply(data, [self.reading(0.44)], NOW)
        self.assertEqual(result["updated"], "2026-12-28T10:00:01Z")

    def test_input_is_not_modified(self):
        before = copy.deepcopy(TARIFFS)
        update_prices.apply(TARIFFS, [self.reading(0.45)], NOW)
        self.assertEqual(TARIFFS, before)


class RunTests(unittest.TestCase):
    def run_with(self, pages):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "tariffs.json"
            target.write_text(json.dumps(TARIFFS), encoding="utf-8")
            code = update_prices.run(target, pages.__getitem__, NOW)
            return code, json.loads(target.read_text(encoding="utf-8"))

    def test_writes_when_all_readers_succeed(self):
        code, result = self.run_with({n: page(n) for n in READERS})
        self.assertEqual(code, 0)
        self.assertEqual(result["updated"], STAMP)

    def test_one_broken_provider_leaves_file_unchanged(self):
        pages = {n: page(n) for n in READERS}
        pages["ewe"] = "<html></html>"
        code, result = self.run_with(pages)
        self.assertEqual(code, 1)
        self.assertEqual(result, TARIFFS)


if __name__ == "__main__":
    unittest.main()
