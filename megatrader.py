"""JARVIS MegaTrader: deterministic, read-only evidence diagnostics.

No order, allocation, or broker-write interface. Thresholds are research
defaults, not validated signals or authorization to trade.
"""
from __future__ import annotations

import math
import json
import sqlite3
from contextlib import closing
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Mapping


@dataclass(frozen=True)
class Check:
    id: str
    domain: str
    metric: str
    unit: str
    op: str
    limit: float
    max_age: int


# Ten independently addressable diagnostics per desk. Ratios and percentages
# are not interchangeable. Age is measured from the observation, not import.
_DESKS = {
    "market": """
spy_vs_50d pct ge 0
spy_vs_200d pct ge 0
breadth_50d pct ge 50
breadth_200d pct ge 50
vol_percentile pct le 90
vol_20d pct le 35
vixy_5d pct le 15
sector_coverage count ge 11
watchlist_missing count eq 0
market_data_delay seconds le 1200
""",
    "macro": """
yield_2y_change bps absle 15
yield_10y_change bps absle 15
curve_change bps absle 15
dollar_change pct absle 1
oil_change pct absle 3
credit_spread_change bps absle 15
fed_event_distance minutes ge 30
cpi_event_distance minutes ge 30
payroll_event_distance minutes ge 30
macro_calendar_verified bool eq 1
""",
    "technical": """
orb_relative_volume ratio ge 1.4
orb_body_fraction ratio ge 0.35
orb_breakout_atr ratio ge 0.1
vwap_distance_atr ratio absle 1.5
ema9_slope pct ge 0
relative_strength_20d pct ge 0
atr_pct pct le 8
spread_bps bps le 15
pullback_depth_atr ratio le 2
support_reward_risk ratio ge 2
""",
    "rotation": """
sector_leader_rs pct ge 0
sector_breadth pct ge 50
momentum_84d pct ge 0
momentum_lag_sessions count eq 5
sector_concentration pct le 25
portfolio_target_vol pct le 15
gross_exposure pct le 100
weekly_turnover pct le 100
rebalance_cost bps le 10
rotation_oos_sharpe ratio ge 1
""",
    "options": """
option_spread_pct pct le 10
option_open_interest count ge 100
option_volume count ge 25
option_dte days ge 30
option_abs_delta ratio ge 0.4
option_iv_percentile pct le 80
option_max_loss_usd usd ge 0
option_defined_risk bool eq 1
option_assignment_reviewed bool eq 1
option_quote_age seconds le 30
""",
    "events": """
news_feed_verified bool eq 1
news_age seconds le 900
earnings_calendar_verified bool eq 1
earnings_distance days ge 2
guidance_verified bool eq 1
filing_age days le 120
headline_sources count ge 2
duplicate_headline_pct pct le 20
sentiment_sample count ge 20
catalyst_conflict_count count eq 0
""",
    "risk": """
trade_risk_pct pct le 1
account_daily_loss_r R le 3
fleet_drawdown_r R le 9
portfolio_heat_pct pct le 3
pairwise_abs_correlation ratio le 0.8
sector_risk_pct pct le 25
buying_power_verified bool eq 1
protective_order_verified bool eq 1
broker_reconciled bool eq 1
kill_switch_armed bool eq 1
""",
    "execution": """
allocation_age seconds le 120
watchdog_age seconds le 120
watchdog_critical_count count eq 0
watchdog_ok bool eq 1
registered_bot_count count eq 12
fleet_budget_usd usd ge 0
order_rejection_pct pct le 2
fill_slippage bps absle 15
duplicate_order_count count eq 0
broker_clock_verified bool eq 1
""",
    "learning": """
completed_episodes count ge 30
untagged_episodes count eq 0
observed_bot_count count eq 12
observed_strategy_count count ge 1
qualified_winning_groups count ge 1
holdout_episodes count ge 10
holdout_net_bps bps ge 0
forward_sessions count ge 30
research_cost_bps bps ge 10
model_drift_alerts count eq 0
""",
    "governance": """
paper_only_verified bool eq 1
runtime_hash_verified bool eq 1
configuration_hash_verified bool eq 1
audit_log_verified bool eq 1
pause_ownership_verified bool eq 1
stale_input_blocks_verified bool eq 1
protective_exit_verified bool eq 1
rollback_tested bool eq 1
forward_recon_mismatches count eq 0
live_release_approved bool eq 1
""",
}

# These are maximum diagnostic ages, not order-boundary freshness guarantees.
_AGES = dict(market=1800, macro=900, technical=60, rotation=86400,
             options=30, events=900, risk=30, execution=120,
             learning=86400, governance=86400)
CHECKS = tuple(
    Check(f"M{di * 10 + i:03}", desk, metric, unit, op, float(limit), _AGES[desk])
    for di, (desk, lines) in enumerate(_DESKS.items())
    for i, line in enumerate(lines.strip().splitlines(), 1)
    for metric, unit, op, limit in [line.split()]
)
BY_METRIC = {c.metric: c for c in CHECKS}
assert len(CHECKS) == len(BY_METRIC) == 100


@dataclass(frozen=True)
class Observation:
    value: float
    observed_at: float
    source: str
    unit: str


def number(v):
    return isinstance(v, (float, int)) and not isinstance(v, bool) and math.isfinite(v)


def epoch(v):
    try:
        if isinstance(v, str):
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
            return dt.timestamp() if dt.tzinfo else None
    except (ValueError, OverflowError):
        pass
    return float(v) if number(v) else None


def evaluate(evidence: Mapping[str, Observation], now=None):
    """Unknown, stale and invalid are distinct from a measured pass.
    Only fixed catalog strings, numbers and statuses are emitted.
    """
    now = time.time() if now is None else now
    if not number(now):
        raise ValueError("invalid evaluation clock")
    rows = []
    for c in CHECKS:
        e = evidence.get(c.metric)
        status, value = "unknown", None
        if e is not None:
            if (not isinstance(e, Observation) or not number(e.value)
                    or not number(e.observed_at) or not isinstance(e.source, str)
                    or not e.source.strip() or e.unit != c.unit
                    or (c.unit == "bool" and e.value not in (0, 1))
                    or (c.unit in ("count", "seconds", "minutes", "days") and e.value < 0)
                    or (c.unit == "count" and e.value % 1)):
                status = "invalid"
            elif e.observed_at > now:
                status = "invalid"
            elif now - e.observed_at > c.max_age:
                status = "stale"
            else:
                value = e.value
                passed = {"ge": value >= c.limit, "le": value <= c.limit,
                          "eq": value == c.limit, "absle": abs(value) <= c.limit}[c.op]
                status = "pass" if passed else "flag"
        rows.append(dict(id=c.id, domain=c.domain, metric=c.metric,
                         unit=c.unit, op=c.op, limit=c.limit,
                         status=status, value=value))
    return rows


def native_evidence(snapshot, allocation, watchdog, review, synced, now):
    """Adapt existing JARVIS outputs; never invent unavailable inputs.
    Snapshot data is delayed research, never execution-grade.
    """
    out = {}
    def put(metric, value, stamp, source):
        if value is not None and stamp is not None:
            out[metric] = Observation(value, stamp, source, BY_METRIC[metric].unit)
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    data_at = epoch(snapshot.get("data_through"))
    as_of = epoch(snapshot.get("as_of"))
    regime = snapshot.get("regime") or {}
    if isinstance(regime, dict):
        for metric in ("spy_vs_50d", "spy_vs_200d", "breadth_50d",
                       "breadth_200d", "vol_percentile", "vol_20d", "vixy_5d"):
            put(metric, regime.get(metric), data_at, "jarvis_market_delayed")
    for key, metric in (("sectors", "sector_coverage"), ("missing", "watchlist_missing")):
        if isinstance(snapshot.get(key), list):
            put(metric, len(snapshot[key]), data_at, "jarvis_market_delayed")
    if as_of is not None and data_at is not None and data_at <= as_of:
        put("market_data_delay", now - data_at, as_of, "jarvis_market_delayed")
    def stamp(report):
        age = report.get("age_s")
        return now - age if number(age) else None
    if isinstance(allocation, dict) and allocation:
        at = stamp(allocation)
        put("allocation_age", allocation.get("age_s"), at, "megaempire_allocation")
        put("fleet_budget_usd", allocation.get("fleet_budget"), at, "megaempire_allocation")
        # Allocation rows aren't proof of the registered roster.
    if isinstance(watchdog, dict) and watchdog:
        at = stamp(watchdog)
        put("watchdog_age", watchdog.get("age_s"), at, "megaempire_watchdog")
        ok = watchdog.get("ok")
        if isinstance(ok, bool):
            put("watchdog_ok", int(ok), at, "megaempire_watchdog")
        if isinstance(watchdog.get("issues"), list):
            put("watchdog_critical_count", sum(isinstance(i, dict) and i.get("severity") == "critical"
                for i in watchdog["issues"]), at, "megaempire_watchdog")
    if isinstance(review, dict) and review:
        at = epoch(synced)
        for key, metric in (("total", "completed_episodes"), ("untagged", "untagged_episodes")):
            put(metric, review.get(key), at, "jarvis_fleet_review")
        for key, metric in (("bot_count", "observed_bot_count"), ("strategy_count", "observed_strategy_count")):
            put(metric, review.get(key), at, "jarvis_fleet_review")
        # JARVIS's winning verdict is NOT the governor's qualification.
    return out


def summary(rows, domain=""):
    """Compact voice response; use a desk for detail. No source text echoed."""
    if domain and domain not in _DESKS:
        return "Unknown desk. Choose: " + ", ".join(_DESKS) + "."
    shown = [r for r in rows if not domain or r["domain"] == domain]
    counts = {s: sum(r["status"] == s for r in shown)
              for s in ("pass", "flag", "unknown", "stale", "invalid")}
    head = ("MegaTrader research diagnostics only (no trade clearance): "
            + ", ".join(f"{v} {k}" for k, v in counts.items()) + ".")
    if not domain:
        return head + "\n" + "\n".join(
            f"{d}: {sum(r['status'] in ('pass','flag') for r in rows if r['domain']==d)}/10 measured"
            for d in _DESKS)
    return head + "\n" + "\n".join(
        f"{r['id']} {r['metric']}: {r['status']}"
        + (f" ({r['value']:g} {r['unit']}; {r['op']} {r['limit']:g})" if r["value"] is not None else "")
        for r in shown)


def cached_metrics(path):
    """Read one SQLite snapshot without creating or modifying its database."""
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        db.execute("BEGIN")
        def state(key):
            try:
                row = db.execute("SELECT value FROM market_state WHERE key=?", (key,)).fetchone()
                return json.loads(row[0]) if row else None
            except (sqlite3.Error, ValueError):
                return None
        snap, synced = state("snapshot"), state("fleet_synced")
        try:
            total, untagged, bots = db.execute(
                "SELECT count(*), count(CASE WHEN strategy='' THEN 1 END), "
                "count(DISTINCT bot) FROM fleet_trades").fetchone()
            strategies = db.execute(
                "SELECT count(*) FROM (SELECT DISTINCT bot,strategy FROM fleet_trades "
                "WHERE strategy!='')").fetchone()[0]
            review = {"total": total, "untagged": untagged,
                      "bot_count": bots, "strategy_count": strategies}
        except sqlite3.Error:
            review = {}
        return snap, review, synced


def current_rows():
    """Read cached JARVIS/MegaEmpire evidence; no refresh, repair or trading."""
    import market
    import fleet
    def read(fn, default):
        try:
            return fn()
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError,
                KeyError, sqlite3.Error):
            return default
    snap, review, synced = read(lambda: cached_metrics(market.db_path()), ({}, {}, None))
    if fleet.enabled():
        alloc = read(fleet.overwatch, {})
        watch = read(fleet.watch_report, {})
    else:
        alloc, watch, review, synced = {}, {}, {}, None
    now = time.time()
    return evaluate(native_evidence(snap, alloc, watch, review, synced, now), now)


def main():
    """Offline analysis of an explicitly supplied evidence JSON; never broker access."""
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    data = json.loads(args.evidence.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        parser.error("evidence must be an object keyed by metric")
    obs = {}
    for metric, entry in data.items():
        if metric not in BY_METRIC:
            parser.error("unknown metric")
        try:
            obs[metric] = Observation(**entry)
        except (TypeError, ValueError):
            # Distinguish malformed supplied evidence from absent evidence.
            obs[metric] = Observation(None, None, "", "")
    print(json.dumps(evaluate(obs), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
