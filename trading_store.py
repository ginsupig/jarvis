"""Versioned, immutable prospective plans, observations, outcomes and forecasts.

A stock outcome never stands in for an option outcome. All cash amounts are USD.
Broker-reported and locally simulated results remain distinct populations.
"""
from __future__ import annotations
import hashlib
import json
import time
from contextlib import closing
import market

PROTOCOL = 'trading-v1'
PAPER_POLICY = dict(version='paper-v1', option_fee_per_leg_side=0.65, slippage_bps=1.0,
                    minimum_option_slippage=0.01, displayed_size_participation=0.25, latency_seconds=0.5)


def encode(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)


def init_db():
    market.init_db()
    with closing(market._connect()) as conn, conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS trading_plans (
          id TEXT PRIMARY KEY, created REAL NOT NULL, protocol TEXT NOT NULL,
          symbol TEXT NOT NULL, instrument TEXT NOT NULL, strategy TEXT NOT NULL,
          regime TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS trading_marks (
          plan TEXT NOT NULL, observed REAL NOT NULL, payload TEXT NOT NULL,
          PRIMARY KEY(plan,observed));
        CREATE TABLE IF NOT EXISTS trading_outcomes (
          plan TEXT PRIMARY KEY, resolved REAL NOT NULL, population TEXT NOT NULL,
          net REAL NOT NULL, risk REAL NOT NULL, components TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS trading_forecasts (
          plan TEXT PRIMARY KEY, created REAL NOT NULL, probability REAL,
          baseline REAL, training_end REAL, sample_n INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS trading_service_state (
          key TEXT PRIMARY KEY, payload TEXT NOT NULL);
        """)


def state(key, value=None):
    init_db()
    with closing(market._connect()) as conn, conn:
        if value is not None:
            conn.execute('INSERT OR REPLACE INTO trading_service_state VALUES (?,?)',(key,encode(value)))
        row=conn.execute('SELECT payload FROM trading_service_state WHERE key=?',(key,)).fetchone()
    return json.loads(row[0]) if row else None


def register(symbol, instrument, strategy, regime, payload, created=None):
    from trading_quality import contract, number
    import re
    if not re.fullmatch(r'[A-Z]{1,6}',symbol): raise ValueError('underlying ticker required')
    if instrument not in ('stock','option','debit_spread'): raise ValueError('unsupported instrument')
    legs=payload.get('legs')
    if not isinstance(legs,list) or len(legs) != (2 if instrument=='debit_spread' else 1):
        raise ValueError('exact legs required')
    if instrument=='stock':
        if legs[0].get('symbol')!=symbol or legs[0].get('side')!='buy': raise ValueError('long stock only')
    else:
        contracts=[]
        for leg in legs:
            c=contract(leg.get('symbol'))
            if c['underlying']!=symbol or leg.get('side') not in ('buy','sell'): raise ValueError('invalid option leg')
            contracts.append(c)
        if legs[0]['side']!='buy': raise ValueError('long/debit structures only')
        if instrument=='debit_spread':
            a,b=contracts
            if legs[1]['side']!='sell' or a['expiration']!=b['expiration'] or a['type']!=b['type']:
                raise ValueError('same-expiration vertical required')
            if (b['strike']-a['strike'])*(1 if a['type']=='call' else -1)<=0:
                raise ValueError('debit vertical strike order required')
            limit=number(payload.get('limit_price'))
            if limit is None or not 0<limit<abs(b['strike']-a['strike']):
                raise ValueError('debit vertical price must lie within its strike width')
    for key in ('risk_per_unit','limit_price','max_hold_seconds'):
        value=number(payload.get(key))
        if value is None or value<=0: raise ValueError('positive risk, debit limit and holding limit required')
    multiplier=1 if instrument=="stock" else 100
    if payload["risk_per_unit"]+0.000001<payload["limit_price"]*multiplier:
        raise ValueError("full debit risk must be reserved; stops do not cap losses")
    if payload['max_hold_seconds']>90*86400: raise ValueError('holding horizon exceeds supported 90 days')
    if not isinstance(strategy,str) or len(strategy)>100 or not isinstance(regime,str) or len(regime)>60:
        raise ValueError('bounded strategy/regime required')
    payload=dict(payload,execution_policy=dict(PAPER_POLICY))
    created=time.time() if created is None else created
    if number(created) is None or created<0: raise ValueError('valid registration timestamp required')
    init_db()
    identity=hashlib.sha256(encode([PROTOCOL,symbol,instrument,strategy,regime,payload,created]).encode()).hexdigest()
    with closing(market._connect()) as conn,conn:
        conn.execute('INSERT OR IGNORE INTO trading_plans VALUES (?,?,?,?,?,?,?,?)',
                     (identity,created,PROTOCOL,symbol,instrument,strategy,regime,encode(payload)))
    return identity


def plan(identity):
    init_db()
    with closing(market._connect()) as conn:
        row=conn.execute('SELECT * FROM trading_plans WHERE id=?',(identity,)).fetchone()
    return dict(row,payload=json.loads(row['payload'])) if row else None


def observe(identity, quotes, observed=None):
    from trading_quality import quote_report
    registered=plan(identity)
    if registered is None: raise ValueError('unknown plan')
    observed=time.time() if observed is None else observed
    if observed<=registered['created']: raise ValueError('observation must follow registration')
    expected={leg['symbol'] for leg in registered['payload']['legs']}
    if set(quotes)!=expected: raise ValueError('all and only registered legs required')
    for symbol,quote in quotes.items():
        if quote.get('symbol')!=symbol: raise ValueError('quote identity mismatch')
        if not quote_report(quote,observed)['executable']: raise ValueError('unusable observation')
    with closing(market._connect()) as conn,conn:
        conn.execute('INSERT OR IGNORE INTO trading_marks VALUES (?,?,?)',(identity,observed,encode(quotes)))


def resolve(identity, population, net, risk, components, resolved=None):
    from trading_quality import number
    registered=plan(identity)
    resolved=time.time() if resolved is None else resolved
    if not registered or resolved<=registered['created']: raise ValueError('future outcome required')
    if population not in ('local_paper','broker_paper'): raise ValueError('explicit paper population required')
    if number(net) is None or number(risk) is None or risk<=0: raise ValueError('finite P&L and positive risk required')
    # Every result reconciles exactly to independently persisted cash-flow components.
    required=('gross_mid','spread_cost','slippage_cost','fees')
    if set(components)!=set(required) or any(number(components[k]) is None for k in required):
        raise ValueError('complete finite attribution required')
    if any(components[k]<0 for k in required[1:]): raise ValueError('costs cannot be negative')
    expected=components['gross_mid']-sum(components[k] for k in required[1:])
    if abs(net-expected)>0.000001: raise ValueError('P&L does not reconcile')
    with closing(market._connect()) as conn,conn:
        changed=conn.execute('INSERT OR IGNORE INTO trading_outcomes VALUES (?,?,?,?,?,?)',
             (identity,resolved,population,net,risk,encode(components))).rowcount
    return bool(changed)


def outcomes(strategy=None, regime=None, instrument=None, before=None, population='local_paper'):
    init_db()
    query='SELECT p.*,o.resolved,o.population,o.net,o.risk,o.components,f.probability,f.baseline FROM trading_plans p JOIN trading_outcomes o ON o.plan=p.id LEFT JOIN trading_forecasts f ON f.plan=p.id WHERE p.protocol=? AND o.population=?'
    args=[PROTOCOL,population]
    for column,value in (('p.strategy',strategy),('p.regime',regime),('p.instrument',instrument)):
        if value is not None: query+=' AND '+column+'=?';args.append(value)
    if before is not None: query+=' AND o.resolved<?';args.append(before)
    query+=' ORDER BY o.resolved,p.id'
    with closing(market._connect()) as conn: rows=conn.execute(query,args).fetchall()
    return [dict(r,components=json.loads(r['components'])) for r in rows]


def forecast(identity, probability, baseline, training_end, sample_n):
    from trading_quality import number
    registered=plan(identity)
    if not registered: raise ValueError('unknown plan')
    for value in (probability,baseline):
        if value is not None and (number(value) is None or not 0<=value<=1): raise ValueError('invalid probability')
    if training_end is not None and training_end>=registered['created']: raise ValueError('forecast training leaks future')
    with closing(market._connect()) as conn,conn:
        if conn.execute('SELECT 1 FROM trading_outcomes WHERE plan=?',(identity,)).fetchone():
            raise ValueError('cannot create a forecast after resolution')
        conn.execute('INSERT OR IGNORE INTO trading_forecasts VALUES (?,?,?,?,?,?)',
                     (identity,registered['created'],probability,baseline,training_end,sample_n))
