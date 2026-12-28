"""Validated market observations. Receipt time is never substituted for quote time."""
from __future__ import annotations
import math
import re
import time
from datetime import datetime, date, timezone

OCC = re.compile(r"([A-Z]{1,6})([0-9]{6})([CP])([0-9]{8})")
FEEDS = frozenset(('opra', 'tradier', 'sip', 'iex'))


def number(value):
    if isinstance(value, bool): return None
    try: result = float(value)
    except (TypeError, ValueError): return None
    return result if math.isfinite(result) else None


def timestamp(value):
    numeric = number(value)
    if numeric is not None:
        return numeric / 1000 if numeric > 100000000000 else numeric
    if not isinstance(value, str): return None
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return dt.timestamp() if dt.tzinfo is not None else None
    except (ValueError, OverflowError): return None


def contract(symbol):
    match = OCC.fullmatch(str(symbol))
    if not match: raise ValueError('standard OCC contract identifier required')
    root, ymd, kind, strike = match.groups()
    expiry = date.fromisoformat(f'20{ymd[:2]}-{ymd[2:4]}-{ymd[4:]}')
    value = int(strike) / 1000
    if value <= 0: raise ValueError('positive strike required')
    return dict(underlying=root, expiration=expiry.isoformat(), type='call' if kind == 'C' else 'put', strike=value)


def quote_report(quote, now=None, max_age=60.0, max_spread=0.10, require_size=False):
    now = time.time() if now is None else now
    bid, ask = number(quote.get('bid')), number(quote.get('ask'))
    issues = []
    valid = bid is not None and ask is not None and 0 <= bid <= ask and ask > 0
    if not valid: issues.append('invalid_bid_ask')
    times = [timestamp(quote.get(key)) for key in ('bid_time', 'ask_time')]
    if None in times: issues.append('missing_quote_time')
    elif max(times) > now + 5: issues.append('future_quote')
    elif now - min(times) > max_age: issues.append('stale_quote')
    if quote.get('feed') not in FEEDS: issues.append('unverified_or_indicative_feed')
    if valid:
        mid = (bid + ask) / 2
        if ask - bid > max(0.05, max_spread * mid): issues.append('wide_spread')
    if require_size:
        sizes = [number(quote.get(key)) for key in ('bid_size', 'ask_size')]
        if any(value is None or value <= 0 or value != int(value) for value in sizes):
            issues.append('missing_displayed_size')
    return dict(analytics_ok=valid, executable=not issues, issues=issues,
                age_seconds=None if None in times else now - min(times),
                feed=quote.get('feed', 'unknown'))


def contract_report(quote):
    issues = []
    try:
        parsed = contract(quote.get('symbol'))
        for key in ('expiration', 'type', 'strike'):
            if quote.get(key) != parsed[key]: issues.append('contract_identity_mismatch')
    except (TypeError, ValueError): issues.append('unsupported_contract_identifier')
    if quote.get('multiplier_verified') is not True or number(quote.get('multiplier')) != 100:
        issues.append('standard_deliverable_unverified')
    if quote.get('deliverable_verified') is not True:
        issues.append('deliverable_unverified')
    return dict(verified=not issues, issues=sorted(set(issues)))


def bars_report(rows, expected_day=None):
    issues, previous = [], None
    for row in rows:
        try:
            day = date.fromisoformat(row['t'])
        except (KeyError, ValueError, TypeError):
            issues.append('invalid_bar_date'); continue
        if previous is not None and day <= previous: issues.append('unordered_or_duplicate_bars')
        previous = day
        values = [number(row.get(k)) for k in ('o', 'h', 'l', 'c', 'v')]
        if any(v is None for v in values): issues.append('nonfinite_bar'); continue
        o,h,l,c,v = values
        if min(o,h,l,c) <= 0 or v < 0 or h < max(o,c) or l > min(o,c) or l > h:
            issues.append('invalid_ohlcv')
    if not rows: issues.append('missing_bars')
    if expected_day and (not rows or rows[-1]['t'] != expected_day): issues.append('stale_daily_history')
    return dict(valid=not issues, issues=sorted(set(issues)), count=len(rows))
