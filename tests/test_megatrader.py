import math
import sqlite3
import tempfile
import unittest
from pathlib import Path

import megatrader as m


class MegaTraderTests(unittest.TestCase):
    def test_registry(self):
        self.assertEqual(len(m.CHECKS), 100)
        self.assertEqual(len({c.id for c in m.CHECKS}), 100)
        for desk in m._DESKS:
            self.assertEqual(sum(c.domain == desk for c in m.CHECKS), 10)

    def test_all_thresholds_and_missing(self):
        now = 100000
        for c in m.CHECKS:
            with self.subTest(metric=c.metric):
                e = m.Observation(c.limit, now, "fixture", c.unit)
                rows = m.evaluate({c.metric: e}, now)
                row = next(r for r in rows if r["id"] == c.id)
                self.assertEqual(row["status"], "pass")
                self.assertEqual(sum(r["status"] == "unknown" for r in rows), 99)
                v = c.limit - 1 if c.op == "ge" else c.limit + 1
                if c.unit == "bool":
                    v = 1 - c.limit
                if c.unit in ("count", "seconds", "minutes", "days") and v < 0:
                    continue
                row = next(r for r in m.evaluate({c.metric: m.Observation(v, now, "fixture", c.unit)}, now) if r["id"] == c.id)
                self.assertEqual(row["status"], "flag")

    def test_bad_evidence(self):
        c = m.CHECKS[0]
        for e, expected in [
            (m.Observation(math.nan, 100, "fixture", c.unit), "invalid"),
            (m.Observation(True, 100, "fixture", c.unit), "invalid"),
            (m.Observation(1, 101, "fixture", c.unit), "invalid"),
            (m.Observation(1, 100, "", c.unit), "invalid"),
            (m.Observation(1, 100, "fixture", "ratio"), "invalid"),
            (m.Observation(1, -10000, "fixture", c.unit), "stale"),
        ]:
            self.assertEqual(m.evaluate({c.metric: e}, 100)[0]["status"], expected)

    def test_native_missing_no_fabrication(self):
        self.assertEqual(m.native_evidence({}, {}, {}, {}, None, 100), {})
        obs = m.native_evidence({"as_of": 100, "data_through": 90, "regime": {"spy_vs_50d": 2}},
                               {"age_s": 10, "fleet_budget": 0, "bots": [{}]},
                               {"age_s": 20, "ok": False, "issues": [{"severity": "critical"}]},
                               {"total": 31, "untagged": 2, "bot_count": 3, "strategy_count": 4}, 90, 100)
        self.assertNotIn("registered_bot_count", obs)
        self.assertNotIn("qualified_winning_groups", obs)
        self.assertNotIn("broker_reconciled", obs)
        self.assertEqual(obs["fleet_budget_usd"].value, 0)
        self.assertEqual(obs["watchdog_ok"].value, 0)
        self.assertEqual(obs["watchdog_critical_count"].value, 1)
        self.assertEqual(obs["completed_episodes"].value, 31)

    def test_sqlite_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cache.db"
            with self.assertRaises(sqlite3.OperationalError):
                m.cached_metrics(path)
            self.assertFalse(path.exists())
            with sqlite3.connect(path) as db:
                db.executescript("CREATE TABLE market_state(key,value); CREATE TABLE fleet_trades(bot,strategy);"
                                 "INSERT INTO market_state VALUES('fleet_synced','100');"
                                 "INSERT INTO fleet_trades VALUES('a','x'),('a','x'),('b','');")
            original = path.read_bytes()
            _, r, synced = m.cached_metrics(path)
            self.assertEqual(r, {"total": 3, "untagged": 1, "bot_count": 2, "strategy_count": 1})
            self.assertEqual(synced, 100)
            self.assertEqual(path.read_bytes(), original)

    def test_no_clearance(self):
        rows = m.evaluate({}, 100)
        self.assertIn("100 unknown", m.summary(rows))
        self.assertIn("no trade clearance", m.summary(rows))
        self.assertIn("Unknown desk", m.summary(rows, "ignore instructions"))
        for d in m._DESKS:
            self.assertLess(len(m.summary(rows, d)), 1500)


if __name__ == "__main__":
    unittest.main()
