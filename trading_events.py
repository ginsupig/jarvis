"""Source-backed event calendar. Absence of records is never proof of no events.

Coverage is explicitly attested per symbol/kind/date interval and expires.
No unsupported earnings date is inferred from prior reporting patterns.
"""
from __future__ import annotations
import hashlib
import json
import time
from contextlib import closing
from datetime import date, timedelta
from urllib.parse import urlsplit
import market
from trading_quality import contract, number

KINDS=('earnings','dividend','split','macro')


def init_db():
    market.init_db()
    with closing(market._connect()) as conn,conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS trading_event_snapshots (
          id TEXT PRIMARY KEY,symbol TEXT NOT NULL,kind TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,
          verified REAL NOT NULL,expires REAL NOT NULL,source TEXT NOT NULL,payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS trading_events (
          id TEXT PRIMARY KEY,symbol TEXT NOT NULL,kind TEXT NOT NULL,day TEXT NOT NULL,
          amount REAL,source TEXT NOT NULL,known_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS trading_event_coverage (
          symbol TEXT NOT NULL,kind TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,
          verified REAL NOT NULL,expires REAL NOT NULL,source TEXT NOT NULL,
          PRIMARY KEY(symbol,kind,start,end));
        """)


def _source(source):
    parsed=urlsplit(source)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or len(source)>1000:
        raise ValueError('public HTTPS evidence URL required')


def ingest(symbol,kind,start,end,events,source,now=None,ttl=86400):
    import re
    if not re.fullmatch(r'[A-Z]{1,6}|MARKET',symbol) or kind not in KINDS: raise ValueError('invalid event scope')
    if date.fromisoformat(start)>date.fromisoformat(end): raise ValueError('invalid coverage interval')
    if not isinstance(events,list) or len(events)>1000: raise ValueError('bounded event list required')
    if number(ttl) is None or not 60<=ttl<=86400: raise ValueError('coverage refresh within 24 hours required')
    _source(source); now=time.time() if now is None else now
    validated=[]
    for event in events:
        day=date.fromisoformat(event['day']).isoformat()
        if not start<=day<=end: raise ValueError('event outside coverage')
        amount=number(event.get('amount'))
        if kind=='dividend' and (amount is None or amount<0): raise ValueError('dividend cash amount required')
        identity=hashlib.sha256(json.dumps([symbol,kind,day,amount,source]).encode()).hexdigest()
        validated.append((identity,symbol,kind,day,amount,source,now))
    init_db()
    with closing(market._connect()) as conn,conn:
        conn.executemany('INSERT OR IGNORE INTO trading_events VALUES (?,?,?,?,?,?,?)',validated)
        snapshot_id=hashlib.sha256(json.dumps([symbol,kind,start,end,now,source,events],sort_keys=True).encode()).hexdigest()
        conn.execute("INSERT OR IGNORE INTO trading_event_snapshots VALUES (?,?,?,?,?,?,?,?,?)",
                     (snapshot_id,symbol,kind,start,end,now,now+ttl,source,json.dumps(events,allow_nan=False)))
        conn.execute('INSERT OR REPLACE INTO trading_event_coverage VALUES (?,?,?,?,?,?,?)',
                     (symbol,kind,start,end,now,now+ttl,source))


def calendar(symbol,start,end,now=None,kinds=('earnings','dividend','split')):
    now=time.time() if now is None else now
    date.fromisoformat(start);date.fromisoformat(end)
    init_db(); events=[]; missing=[]
    with closing(market._connect()) as conn:
        for kind in kinds:
            scope='MARKET' if kind=='macro' else symbol
            coverage=conn.execute('SELECT * FROM trading_event_snapshots WHERE symbol=? AND kind=? AND start<=? AND end>=? AND verified<=? ORDER BY verified DESC LIMIT 1',
                                  (scope,kind,start,end,now)).fetchone()
            if not coverage or coverage['expires']<now:
                missing.append(kind)
            if coverage:
                for event in json.loads(coverage['payload']):
                    if start<=event['day']<=end:
                        events.append(dict(event,symbol=scope,kind=kind,source=coverage['source'],known_at=coverage['verified']))
    return dict(complete=not missing,missing_coverage=missing,events=events,asof=now)


def lifecycle(quote,side,spot,start,end,now=None):
    c=contract(quote['symbol'])
    events=calendar(c['underlying'],start,end,now)
    warnings=[]
    if not events['complete']: warnings.append('event_coverage_unknown')
    if c['expiration']<=end: warnings.append('expiration_inside_holding_period')
    if quote.get('exercise_style') not in ('american','european'): warnings.append('exercise_style_unknown')
    if quote.get('settlement') not in ('physical','cash'): warnings.append('settlement_unknown')
    for event in events['events']:
        if event['kind']=='split': warnings.append('contract_adjustment_event')
        if event['kind']=='earnings': warnings.append('earnings_inside_holding_period')
        if side=='sell' and c['type']=='call' and event['kind']=='dividend':
            extrinsic=(quote.get('mid') or 0)-max(0,spot-c['strike'])
            if event['amount']>=extrinsic: warnings.append('elevated_early_assignment_exposure')
    if side=='sell' and quote.get('exercise_style')=='american': warnings.append('early_assignment_possible')
    return dict(clear=events['complete'] and not warnings,warnings=sorted(set(warnings)),calendar=events,
                exercise_style=quote.get('exercise_style','unknown'),settlement=quote.get('settlement','unknown'))


def refresh_finnhub(symbols,start,end,client=None):
    """Optional provider; credentials/entitlements absent => unknown, never empty coverage."""
    import os
    import httpx
    key=os.getenv('FINNHUB_API_KEY','').strip()
    if not key: return {'configured':False,'updated':0,'failed':[]}
    own=client is None; client=client or httpx.Client(timeout=10)
    updated=0;failed=[]
    try:
        for symbol in list(dict.fromkeys(symbols))[:25]:
            for kind,path in (('earnings','calendar/earnings'),('dividend','stock/dividend'),('split','stock/split')):
                try:
                    response=client.get('https://finnhub.io/api/v1/'+path,params={'symbol':symbol,'from':start,'to':end},headers={'X-Finnhub-Token':key})
                    response.raise_for_status(); body=response.json()
                    rows=body.get('earningsCalendar') if kind=='earnings' and isinstance(body,dict) else body
                    if not isinstance(rows,list): raise ValueError('invalid provider response')
                    events=[]
                    for row in rows:
                        if row.get('symbol',symbol)!=symbol: continue
                        day=date.fromisoformat(row['date']).isoformat()
                        if not start<=day<=end: continue
                        event={'day':day}
                        if kind=='dividend':
                            if row.get('currency')!='USD': raise ValueError('non-USD dividend unsupported')
                            event['amount']=row['amount']
                        events.append(event)
                    ingest(symbol,kind,start,end,events,'https://api.finnhub.io/api/v1/'+path)
                    updated+=1
                except (httpx.HTTPError,ValueError,KeyError,TypeError):
                    failed.append({'symbol':symbol,'kind':kind})
    finally:
        if own: client.close()
    return {'configured':True,'updated':updated,'failed':failed}
