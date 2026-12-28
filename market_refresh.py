"""Scheduled fallback for the JARVIS market study. No trading or notifications."""
import json
import os
import time
from pathlib import Path

from dotenv import load_dotenv


def needs_update(phase, session, now, snapshot, studied, interval, delay):
    if session is None:
        return False
    if phase == "closed":
        return (now - session.close).total_seconds() >= (delay + 1) * 60 and (
            studied != session.day or snapshot.get("session", {}).get("day") != session.day)
    return (snapshot.get("session", {}).get("day") != session.day
            or not 0 <= snapshot.get("age", -1) < interval * 60)


def main():
    load_dotenv(Path(__file__).with_name(".env"), override=True)
    import market
    import fleet
    if not (market.enabled_by_env() and market.autostart() and fleet.enabled()):
        return
    market.init_db()
    engine = market.MarketEngine()
    client = engine._default_client()
    if client is None:
        raise RuntimeError("JARVIS market data is unconfigured")
    now = market.to_et(engine._clock())
    phase, session, _ = market.market_phase(engine._sessions(client, now.date()), now)
    snap = market.get_state("snapshot") or {}
    if snap.get("as_of"):
        snap["age"] = time.time() - market.parse_utc(snap["as_of"]).timestamp()
    updated = needs_update(phase, session, now, snap, market.get_state("studied_day"),
                           market.interval_minutes(), market.DATA_DELAY_MIN)
    if updated:
        engine._cycle(force=True)
    snap = market.get_state("snapshot") or {}
    if not snap.get("as_of"):
        raise RuntimeError("Missing market snapshot")
    expected = market.parse_utc(snap["as_of"]).timestamp()
    try:
        current = json.loads(fleet.export_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        current = {}
    if current.get("updated_epoch") != expected and not fleet.export_view():
        raise RuntimeError("Market export failed")
    status = dict(checked=time.time(), refreshed=updated, phase=phase,
                  session=snap["session"]["day"], observation=expected)
    path = fleet.export_path().with_name("market_refresh_status.json")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, indent=2), encoding="utf-8")
    os.replace(tmp, path)


if __name__ == "__main__":
    main()
