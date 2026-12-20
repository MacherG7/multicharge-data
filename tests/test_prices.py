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

    def test_unknown_future_date_rejected(self):
        with self.assertRaises(ValueError):
            update_prices.apply(TARIFFS, [self.reading(0.59, "aral-klassik", "2027-06-01")], NOW)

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
