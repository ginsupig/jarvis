"""Durable LOCAL paper exchange. No HTTP order client and no live endpoint.

Quote-side fills, explicit latency/slippage/commission assumptions, displayed-size
participation cap and atomic verticals. A repeated quote cannot refill an order.
Cash, reservations, fills and order transitions commit in one SQLite transaction.
"""
from __future__ import annotations
import hashlib
import json
import math
import time
from contextlib import closing
from datetime import datetime,timezone,timedelta
import market
import trading_store as store
import trading_events
from trading_quality import number,quote_report,contract_report,timestamp

INITIAL_CASH=100000.0
RISK_CAP=500.0
BOOK_RISK_CAP=5000.0
UNDERLYING_RISK_CAP=1000.0
PARTICIPATION=0.25
LATENCY=0.5
OPTION_FEE=0.65  # scenario assumption per contract/leg/side, not a broker tariff
SLIPPAGE_BPS=1.0


def init_db():
    store.init_db()
    with closing(market._connect()) as conn,conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS paper_orders (
          id TEXT PRIMARY KEY,plan TEXT NOT NULL,purpose TEXT NOT NULL,
          created REAL NOT NULL,quantity INTEGER NOT NULL,filled INTEGER NOT NULL DEFAULT 0,
          limit_price REAL NOT NULL,status TEXT NOT NULL,last_quote TEXT,
          UNIQUE(plan,purpose));
        CREATE TABLE IF NOT EXISTS paper_fills (
          id TEXT PRIMARY KEY,order_id TEXT NOT NULL,ts REAL NOT NULL,quantity INTEGER NOT NULL,
          net_price REAL NOT NULL,mid_price REAL NOT NULL,spread REAL NOT NULL,
          slippage REAL NOT NULL,fees REAL NOT NULL,cash_flow REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS paper_liquidity (
          symbol TEXT NOT NULL,quote_key TEXT NOT NULL,side TEXT NOT NULL,used INTEGER NOT NULL,
          PRIMARY KEY(symbol,quote_key,side));
        CREATE TABLE IF NOT EXISTS paper_cash (id INTEGER PRIMARY KEY CHECK(id=1),cash REAL NOT NULL);
        INSERT OR IGNORE INTO paper_cash VALUES (1,100000.0);
        CREATE TABLE IF NOT EXISTS paper_control (id INTEGER PRIMARY KEY CHECK(id=1),halted INTEGER NOT NULL);
        INSERT OR IGNORE INTO paper_control VALUES (1,0);
        """)


def halted():
    init_db()
    with closing(market._connect()) as conn:return bool(conn.execute('SELECT halted FROM paper_control WHERE id=1').fetchone()[0])


def halt(value=True):
    if type(value) is not bool: raise ValueError('boolean halt required')
    init_db()
    with closing(market._connect()) as conn,conn:
        conn.execute('UPDATE paper_control SET halted=? WHERE id=1',(int(value),))
        if value: conn.execute("UPDATE paper_orders SET status='cancelled' WHERE purpose='open' AND status IN ('accepted','partially_filled')")


def _fees(plan,quantity):
    return plan['payload']['execution_policy']['option_fee_per_leg_side']*len(plan['payload']['legs'])*quantity if plan['instrument']!='stock' else 0.0


def _mult(plan):
    return 1 if plan['instrument']=='stock' else 100


def _reservations(conn):
    total=0.0
    for row in conn.execute("SELECT o.*,p.instrument,p.payload FROM paper_orders o JOIN trading_plans p ON p.id=o.plan WHERE o.purpose='open' AND o.status IN ('accepted','partially_filled')"):
        remaining=row['quantity']-row['filled'];plan=dict(row,payload=json.loads(row['payload']))
        total+=remaining*row['limit_price']*_mult(plan)+_fees(plan,remaining)
    return total


def submit(identity,quantity,approved=False,now=None):
    if approved is not True: raise ValueError('explicit paper approval required')
    if type(quantity) is not int or quantity<=0: raise ValueError('positive integer units required')
    init_db(); plan=store.plan(identity)
    if plan is None: raise ValueError('unknown registered plan')
    now=time.time() if now is None else now
    if now<plan['created']: raise ValueError('approval predates plan')
    risk=plan['payload']['risk_per_unit']*quantity+2*_fees(plan,quantity)
    if risk>RISK_CAP: raise ValueError('local paper risk cap exceeded')
    debit=plan['payload']['limit_price']*_mult(plan)*quantity+_fees(plan,quantity)
    order_id=hashlib.sha256((identity+':open').encode()).hexdigest()
    with closing(market._connect()) as conn,conn:
        conn.execute('BEGIN IMMEDIATE')
        existing=conn.execute('SELECT * FROM paper_orders WHERE id=?',(order_id,)).fetchone()
        if existing:
            if existing['quantity']!=quantity: raise ValueError('idempotent approval quantity mismatch')
            return order_id
        if now-plan['created']>300: raise ValueError('plan must be approved within five minutes')
        if conn.execute('SELECT halted FROM paper_control WHERE id=1').fetchone()[0]: raise ValueError('paper gateway halted')
        cash=conn.execute('SELECT cash FROM paper_cash WHERE id=1').fetchone()[0]
        if debit+_reservations(conn)>cash: raise ValueError('insufficient unreserved paper cash')
        exposures=[]
        for existing_order in conn.execute("SELECT o.*,p.symbol,p.payload,p.instrument FROM paper_orders o JOIN trading_plans p ON p.id=o.plan WHERE o.purpose='open' AND NOT EXISTS (SELECT 1 FROM paper_orders c WHERE c.plan=o.plan AND c.purpose='close' AND c.status='filled')"):
            remaining=existing_order['quantity'] if existing_order['status'] in ('accepted','partially_filled') else existing_order['filled']
            if remaining:
                amount=json.loads(existing_order['payload'])['risk_per_unit']*remaining
                exposures.append((existing_order['symbol'],amount))
        if risk+sum(amount for _,amount in exposures)>BOOK_RISK_CAP: raise ValueError('total paper risk cap exceeded')
        if risk+sum(amount for symbol,amount in exposures if symbol==plan['symbol'])>UNDERLYING_RISK_CAP:
            raise ValueError('underlying paper concentration cap exceeded')
        conn.execute("INSERT INTO paper_orders (id,plan,purpose,created,quantity,limit_price,status) VALUES (?,?,'open',?,?,?,'accepted')",
                     (order_id,identity,now,quantity,plan['payload']['limit_price']))
    return order_id


def cancel(order_id):
    init_db()
    with closing(market._connect()) as conn,conn:
        return bool(conn.execute("UPDATE paper_orders SET status='cancelled' WHERE id=? AND status IN ('accepted','partially_filled')",(order_id,)).rowcount)


def close(identity,now=None):
    init_db(); now=time.time() if now is None else now
    with closing(market._connect()) as conn,conn:
        conn.execute('BEGIN IMMEDIATE')
        entry=conn.execute("SELECT * FROM paper_orders WHERE plan=? AND purpose='open'",(identity,)).fetchone()
        if not entry or not entry['filled']: raise ValueError('no filled position')
        conn.execute("UPDATE paper_orders SET status='cancelled' WHERE id=? AND status IN ('accepted','partially_filled')",(entry['id'],))
        identity_close=hashlib.sha256((identity+':close').encode()).hexdigest()
        conn.execute("UPDATE paper_orders SET status='accepted',created=? WHERE id=? AND status='cancelled' AND filled<quantity",(now,identity_close))
        conn.execute("INSERT OR IGNORE INTO paper_orders (id,plan,purpose,created,quantity,limit_price,status) VALUES (?,?,'close',?,?,0,'accepted')",
                     (identity_close,identity,now,entry['filled']))
    return identity_close


def process(order_id,quotes,now=None,session_open=False):
    now=time.time() if now is None else now
    if not session_open: return dict(filled=0,reason='market_not_verified_open')
    init_db()
    with closing(market._connect()) as conn,conn:
        conn.execute('BEGIN IMMEDIATE')
        row=conn.execute('SELECT * FROM paper_orders WHERE id=?',(order_id,)).fetchone()
        if not row: raise ValueError('unknown order')
        if row['status'] not in ('accepted','partially_filled'): return dict(filled=0,reason='terminal_order')
        if now<row['created']+LATENCY: return dict(filled=0,reason='latency')
        if row['purpose']=='open' and conn.execute('SELECT halted FROM paper_control WHERE id=1').fetchone()[0]:
            return dict(filled=0,reason='halted')
        registered=conn.execute('SELECT * FROM trading_plans WHERE id=?',(row['plan'],)).fetchone()
        plan=dict(registered,payload=json.loads(registered['payload']))
        opening=row['purpose']=='open'
        policy=plan['payload']['execution_policy']
        start=market.to_et(datetime.fromtimestamp(now,timezone.utc)).date()
        if opening:
            deadline=plan['payload'].get('exit_at')
            if plan['payload'].get('style')=='day' and deadline is None:
                return dict(filled=0,reason='holding_calendar_unknown')
            if deadline is not None and now>=deadline: return dict(filled=0,reason='holding_deadline_passed')
            end=(market.to_et(datetime.fromtimestamp(deadline,timezone.utc)).date().isoformat() if deadline is not None
                 else (start+timedelta(seconds=plan['payload']['max_hold_seconds'])).isoformat())
            coverage=trading_events.calendar(plan['symbol'],start.isoformat(),end,now)
            if not coverage['complete']: return dict(filled=0,reason='event_coverage_unknown')
            if coverage['events']: return dict(filled=0,reason='scheduled_event_inside_holding_period')
        capacity=row['quantity']-row['filled'];net=mid=spread=slippage=0.0;quote_times=[];liquidity=[]
        for leg in plan['payload']['legs']:
            quote=quotes.get(leg['symbol'])
            if not quote or quote.get('symbol')!=leg['symbol'] or not quote_report(quote,now,require_size=True)['executable']:
                return dict(filled=0,reason='quote_quality')
            if plan['instrument']!='stock':
                if not contract_report(quote)['verified']: return dict(filled=0,reason='contract_metadata_unknown')
                if quote.get('tradable') is not True: return dict(filled=0,reason='contract_not_verified_tradable')
                if opening:
                    life=trading_events.lifecycle(quote,leg['side'],quote.get('spot') or 0,start.isoformat(),end,now)
                    # Assignment is possible on any American short; that fact is surfaced,
                    # while actual scheduled hazards/unknown coverage block opening.
                    blocking=set(life['warnings'])-{'early_assignment_possible'}
                    if blocking: return dict(filled=0,reason='option_lifecycle')
            side=leg['side'] if opening else ('sell' if leg['side']=='buy' else 'buy')
            sign=1 if side=='buy' else -1
            bid,ask=quote['bid'],quote['ask'];midpoint=(bid+ask)/2
            slip=max(policy['minimum_option_slippage'] if plan['instrument']!='stock' else 0.0,midpoint*policy['slippage_bps']/10000)
            raw=ask if side=='buy' else bid
            price=raw+sign*slip
            if price<0: return dict(filled=0,reason='negative_sell_price')
            net+=sign*price;mid+=sign*midpoint
            spread+=(ask-bid)/2;slippage+=slip
            size=quote['ask_size'] if side=='buy' else quote['bid_size']
            quote_key=store.encode([quote['bid_time'],quote['ask_time']])
            used=conn.execute('SELECT used FROM paper_liquidity WHERE symbol=? AND quote_key=? AND side=?',(leg['symbol'],quote_key,side)).fetchone()
            capacity=min(capacity,max(0,math.floor(size*policy["displayed_size_participation"])-(used[0] if used else 0)))
            liquidity.append((leg['symbol'],quote_key,side))
            quote_times.extend([timestamp(quote['bid_time']),timestamp(quote['ask_time'])])
        if max(quote_times)>now: return dict(filled=0,reason='future_quote')
        if min(quote_times)<=row['created']+policy['latency_seconds']: return dict(filled=0,reason='quote_predates_order_or_latency')
        key=store.encode(quote_times)
        if key==row['last_quote']: return dict(filled=0,reason='quote_already_consumed')
        if opening and net>row['limit_price']: return dict(filled=0,reason='limit_not_marketable')
        if capacity<=0: return dict(filled=0,reason='displayed_liquidity')
        fees=_fees(plan,capacity);cash_flow=-net*_mult(plan)*capacity-fees
        if opening:
            cash=conn.execute('SELECT cash FROM paper_cash WHERE id=1').fetchone()[0]
            if cash+cash_flow<0: return dict(filled=0,reason='insufficient_cash')
        for symbol,quote_key,side in liquidity:
            conn.execute('INSERT INTO paper_liquidity VALUES (?,?,?,?) ON CONFLICT(symbol,quote_key,side) DO UPDATE SET used=used+excluded.used',(symbol,quote_key,side,capacity))
        fill_id=hashlib.sha256((order_id+key).encode()).hexdigest()
        conn.execute('INSERT INTO paper_fills VALUES (?,?,?,?,?,?,?,?,?,?)',
                     (fill_id,order_id,now,capacity,net,mid,spread*_mult(plan)*capacity,
                      slippage*_mult(plan)*capacity,fees,cash_flow))
        filled=row['filled']+capacity;status='filled' if filled==row['quantity'] else 'partially_filled'
        conn.execute('UPDATE paper_orders SET filled=?,status=?,last_quote=? WHERE id=?',(filled,status,key,order_id))
        conn.execute('UPDATE paper_cash SET cash=cash+? WHERE id=1',(cash_flow,))
    reconcile()
    return dict(filled=capacity,net_price=net,status=status)


def reconcile():
    """Recover missing outcome writes after a crash; never invent or resend fills."""
    init_db();issues=[];recovered=0
    with closing(market._connect()) as conn:
        cash=conn.execute('SELECT cash FROM paper_cash WHERE id=1').fetchone()[0]
        expected=INITIAL_CASH+conn.execute('SELECT COALESCE(SUM(cash_flow),0) FROM paper_fills').fetchone()[0]
        if abs(cash-expected)>0.000001: issues.append('paper_cash_mismatch')
        rows=conn.execute("SELECT o.*,p.instrument,p.payload FROM paper_orders o JOIN trading_plans p ON p.id=o.plan WHERE o.purpose='close' AND o.status='filled'").fetchall()
        for row in rows:
            fills=conn.execute('SELECT f.* FROM paper_fills f JOIN paper_orders o ON o.id=f.order_id WHERE o.plan=?',(row['plan'],)).fetchall()
            quantity=row['quantity'];plan=dict(row,payload=json.loads(row['payload']))
            components=dict(gross_mid=-sum(f['mid_price']*f['quantity']*_mult(plan) for f in fills),
                spread_cost=sum(f['spread'] for f in fills),slippage_cost=sum(f['slippage'] for f in fills),fees=sum(f['fees'] for f in fills))
            net=sum(f['cash_flow'] for f in fills)
            recovered+=store.resolve(row['plan'],'local_paper',net,plan['payload']['risk_per_unit']*quantity,components,max(f['ts'] for f in fills))
    if issues: halt(True)
    return dict(consistent=not issues,issues=issues,recovered_outcomes=recovered)


def snapshot():
    init_db()
    with closing(market._connect()) as conn:
        counts={r['status']:r['n'] for r in conn.execute('SELECT status,COUNT(*) n FROM paper_orders GROUP BY status')}
        cash=conn.execute('SELECT cash FROM paper_cash WHERE id=1').fetchone()[0]
        reserved=_reservations(conn)
        active=[dict(r) for r in conn.execute("SELECT * FROM paper_orders WHERE status IN ('accepted','partially_filled') ORDER BY created")]
    return dict(mode='local_paper_only',cash=cash,reserved_cash=reserved,available_cash=cash-reserved,
                halted=halted(),orders=counts,active=active,risk_cap=RISK_CAP,
                assumptions=dict(option_fee_per_leg_side=OPTION_FEE,slippage_bps=SLIPPAGE_BPS,
                                 minimum_option_slippage=0.01,displayed_size_participation=PARTICIPATION,latency_seconds=LATENCY))
