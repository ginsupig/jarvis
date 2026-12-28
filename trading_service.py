"""Trading accuracy service: cached risk, prospective candidates, paper lifecycle.

Research never grants order approval. This service cannot submit a broker order.
Unknown prices, events, Greeks and account coverage are visible in status.
"""
from __future__ import annotations
import asyncio
import json
import logging
import os
import time
from contextlib import closing
from datetime import datetime,timezone,timedelta
import accounts
import market
import options
import portfolio_risk
import paper_gateway
import trading_store as store
import trading_selection
import trading_events
import trading_contracts
from trading_quality import contract,number,quote_report,bars_report

log=logging.getLogger('jarvis.trading')


def calendar_deadline(now,holding_sessions):
    """Verified exchange close, including holidays/early closes; None on failure."""
    client=market.MarketEngine._default_client()
    if client is None:return None
    try:
        day=market.to_et(datetime.fromtimestamp(now,timezone.utc)).date()
        sessions=market.sessions_from_calendar(client.calendar(day,day+timedelta(days=90)))
        future=[session for session in sessions if session.close>market.to_et(datetime.fromtimestamp(now,timezone.utc))]
        if len(future)<holding_sessions:return None
        local=future[holding_sessions-1].close
        tentative=local.replace(tzinfo=timezone.utc)+timedelta(hours=5)
        # Request exit five minutes before the verified close so polling has time.
        return (local.replace(tzinfo=timezone.utc)-market.et_offset(tentative)).timestamp()-300
    except (market.MarketDataError,ValueError):return None
    finally:
        close=getattr(client,'close',None)
        if close:close()


def record_plan(symbol,plan,regime,option=None,now=None):
    now=time.time() if now is None else now
    best=plan['best'];strategy=plan['style']+':'+best['kind']+':'+plan['direction'];identities=[]
    deadline=calendar_deadline(now,plan['hold'])
    holding=(1 if plan['style']=='day' else plan['hold']*2)*86400
    common=dict(underlying_entry=best['entry'],underlying_stop=best['stop'],underlying_target=best['targets'][0],
                entry_kind=best['kind'],style=plan['style'],exit_at=deadline,max_hold_seconds=holding,holding_basis='conservative calendar-day cap; not an exchange-session count',
                exit_policy='underlying stop/first target or time cap; quote-side paper fills only')
    if plan['direction']=='long':
        payload=dict(common,legs=[dict(symbol=symbol,side='buy')],risk_per_unit=best['entry'],limit_price=best['entry'])
        identities.append(store.register(symbol,'stock',strategy,regime,payload,now))
    if option and 'why' not in option:
        try:
            contract(option['symbol'])
            payload=dict(common,legs=option['legs'],risk_per_unit=option['ask']*100,limit_price=option['ask'],
                         scenario=option['scenarios'],quote_quality=option['quote_quality'],lifecycle=option['lifecycle'])
            identities.append(store.register(symbol,'option',strategy,regime,payload,now))
            spread=option.get('spread')
            if spread:
                payload=dict(common,legs=spread['legs'],risk_per_unit=spread['max_loss_per_spread'],limit_price=spread['cost'])
                identities.append(store.register(symbol,'debit_spread',strategy,regime,payload,now))
        except ValueError:
            log.info('nonstandard contract excluded from prospective candidates')
    for identity in identities: trading_selection.register_forecast(identity)
    return identities


def _session_open(now):
    # Use the exchange calendar, including holidays and early closes, not weekday guesses.
    client=market.MarketEngine._default_client()
    if client is None: return False
    try:
        day=market.to_et(datetime.fromtimestamp(now,timezone.utc)).date()
        sessions=market.sessions_from_calendar(client.calendar(day,day))
        checked=time.time()
        phase,current,_=market.market_phase(sessions,market.to_et(datetime.fromtimestamp(checked,timezone.utc)))
        return phase=='open' and current is not None and market.to_et(datetime.fromtimestamp(checked+5,timezone.utc))<current.close
    finally:
        close=getattr(client,'close',None)
        if close: close()


def _plans_to_watch():
    with closing(market._connect()) as conn:
        rows=conn.execute("SELECT p.* FROM trading_plans p WHERE EXISTS (SELECT 1 FROM paper_orders o WHERE o.plan=p.id AND (o.status IN ('accepted','partially_filled') OR (o.purpose='open' AND o.filled>0 AND NOT EXISTS (SELECT 1 FROM paper_orders c WHERE c.plan=p.id AND c.purpose='close' AND c.status='filled')))) ORDER BY p.created LIMIT 100").fetchall()
    return [dict(r,payload=json.loads(r['payload'])) for r in rows]


def monitor_paper(src,now,session_open,clock=None):
    plans=_plans_to_watch();symbols=set()
    for plan in plans:
        symbols.add(plan['symbol']);symbols.update(leg['symbol'] for leg in plan['payload']['legs'])
    if not symbols: return dict(watched=0,issues=[])
    issues=[]
    try: quotes=src.quotes(sorted(symbols))
    except options.OptionsDataError:
        quotes={};issues.append('quote_provider_unavailable')
    trading_contracts.enrich(quotes)
    now=(clock or time.time)()
    if callable(session_open):
        session_open=session_open(now)
        now=(clock or time.time)()
    for symbol,quote in quotes.items():
        try: root=contract(symbol)['underlying']
        except ValueError: continue
        underlying=quotes.get(root,{})
        if quote_report(underlying,now)['executable']:
            quote['spot']=(underlying['bid']+underlying['ask'])/2
    for plan in plans:
        legs={leg['symbol']:quotes[leg['symbol']] for leg in plan['payload']['legs'] if leg['symbol'] in quotes}
        try: store.observe(plan['id'],legs,now)
        except ValueError: issues.append('unusable_quote_observation')
        with closing(market._connect()) as conn:
            entry=conn.execute("SELECT * FROM paper_orders WHERE plan=? AND purpose='open'",(plan['id'],)).fetchone()
        if entry and entry['filled']:
            payload=plan['payload'];underlying=quotes.get(plan['symbol'],{})
            timed=(now>=payload['exit_at']) if payload.get('exit_at') is not None else now-entry['created']>=payload['max_hold_seconds']
            trigger=False
            if quote_report(underlying,now)['executable']:
                spot=(underlying['bid']+underlying['ask'])/2
                direction=1
                if plan['instrument']!='stock': direction=1 if contract(payload['legs'][0]['symbol'])['type']=='call' else -1
                trigger=direction*(spot-payload['underlying_stop'])<=0 or direction*(spot-payload['underlying_target'])>=0
            if timed or trigger: paper_gateway.close(plan['id'],now)
        with closing(market._connect()) as conn:
            active=[dict(r) for r in conn.execute("SELECT * FROM paper_orders WHERE plan=? AND status IN ('accepted','partially_filled') ORDER BY purpose",(plan['id'],))]
        for order in active:
            if order['purpose']=='open':
                if now-order['created']>86400:
                    paper_gateway.cancel(order['id']);continue
                underlying=quotes.get(plan['symbol'],{})
                if not quote_report(underlying,now)['executable']: continue
                spot=(underlying['bid']+underlying['ask'])/2
                target=plan['payload']['underlying_entry'];kind=plan['payload']['entry_kind']
                direction=1 if plan['instrument']=='stock' or contract(plan['payload']['legs'][0]['symbol'])['type']=='call' else -1
                if kind=='pullback' and direction*(spot-target)>0: continue
                if kind=='breakout' and direction*(spot-target)<0: continue
            result=paper_gateway.process(order['id'],legs,now,session_open)
            if not result['filled']: issues.append(result['reason'])
    return dict(watched=len(plans),issues=sorted(set(issues)))


def analysis_snapshot(now=None):
    now=time.time() if now is None else now
    records=store.outcomes()
    contexts=sorted({(r['strategy'],r['regime'],r['instrument']) for r in records})
    assessments=[dict(strategy=s,regime=r,instrument=i,**trading_selection.assess(s,r,i,now)) for s,r,i in contexts]
    with closing(market._connect()) as conn:
        candidates=[dict(row,payload=json.loads(row['payload'])) for row in conn.execute('SELECT * FROM trading_plans ORDER BY created DESC LIMIT 12')]
    return dict(asof=now,protocol=store.PROTOCOL,candidates=candidates,outcomes=len(records),assessments=assessments,
                paper=paper_gateway.snapshot(),risk=store.state('portfolio_risk'),event_provider=store.state('event_provider'),
                paper_monitor=store.state('paper_monitor'),
                evidence_standard='Historical screens are exploratory. Stock support does not establish option P&L. Selection uses only prior context-specific prospective outcomes.',
                learning_population='local_paper; neither real fills nor broker-paper results are pooled into this population')


def publish_assessments(assessments):
    """Reporting-only trading lessons; never fleet policy or run instructions."""
    import hashlib
    import learning_store
    learning_store.init_db()
    for assessment in assessments:
        stats=assessment['stats']
        if stats['n']<trading_selection.MIN_BASKETS: continue
        context=[assessment['strategy'],assessment['regime'],assessment['instrument']]
        key='trading-evidence:'+hashlib.sha256(store.encode(context).encode()).hexdigest()
        title='Prospective trading evidence: '+assessment['instrument']
        body=(f"Local paper only: {stats['n']} nonoverlapping day baskets, "
              f"mean cost-adjusted {stats['net_mean']:+.3f}R, approximate 95% interval "
              f"{stats['ci95'][0]:+.3f} to {stats['ci95'][1]:+.3f}R. "
              f"Context selection {assessment['action']}; deterioration flag {assessment['drift']}. "
              'Adaptive comparisons remain exploratory; no live-trading authorization.')
        existing=learning_store.lessons_by_key(key)
        if existing:
            if existing[0]['status']==learning_store.ACTIVE:
                learning_store.update_lesson_text(existing[0]['id'],title,body)
        else:
            learning_store.add_lesson('trading',title,body,key,'trading_analysis',learning_store.ACTIVE,evidence=stats['n'])


class TradingEngine:
    def __init__(self,interval=60.0):
        self.interval=interval;self._task=None;self.phase='stopped';self.last_error=None;self.last_cycle=None
        self._last_risk=0.0;self._last_events=0.0

    async def start(self):
        if self._task is None and os.getenv('JARVIS_TRADING_ANALYTICS','1')!='0':
            await asyncio.to_thread(paper_gateway.init_db)
            await asyncio.to_thread(trading_events.init_db)
            self._task=asyncio.create_task(self._loop(),name='trading-accuracy')

    async def stop(self):
        task,self._task=self._task,None
        if task:
            task.cancel()
            try: await task
            except asyncio.CancelledError: pass
        self.phase='stopped'

    async def _loop(self):
        while True:
            try:
                self.phase='reviewing'
                await asyncio.to_thread(self.cycle)
                self.last_error=None;self.phase='idle';self.last_cycle=time.time()
            except asyncio.CancelledError: raise
            except Exception as error:
                self.phase='retrying';self.last_error='Trading review postponed ('+type(error).__name__+')'
                log.warning('trading review failed',exc_info=True)
            await asyncio.sleep(self.interval)

    def cycle(self):
        paper_gateway.reconcile();now=time.time();src=None
        try:
            src=options.source()
            if now-self._last_risk>=300:
                snap=accounts.snapshot()
                symbols=[p.get('symbol') for account in snap.get('accounts',[]) for p in account.get('positions',[]) if p.get('symbol')]
                roots=set()
                for symbol in symbols:
                    try: roots.add(contract(symbol)['underlying'])
                    except ValueError: roots.add(symbol)
                try: quotes=src.quotes(sorted(set(symbols)|roots)) if src and symbols else {}
                except options.OptionsDataError: quotes={}
                trading_contracts.enrich(quotes)
                now=time.time()
                for symbol,quote in quotes.items():
                    try: root=contract(symbol)['underlying']
                    except ValueError: continue
                    underlying=quotes.get(root,{})
                    if quote_report(underlying,now)['executable']: quote['spot']=(underlying['bid']+underlying['ask'])/2
                risk=portfolio_risk.analyze(snap,quotes,market.load_bars('1Day',sorted(roots)),now)
                store.state('portfolio_risk',risk);self._last_risk=now
            plans=_plans_to_watch()
            if now-self._last_events>=3600:
                start=market.to_et(datetime.fromtimestamp(now,timezone.utc)).date()
                symbols=sorted({p['symbol'] for p in plans})
                result=trading_events.refresh_finnhub(symbols,start.isoformat(),(start+timedelta(days=90)).isoformat())
                store.state('event_provider',result);self._last_events=now
            if src and plans:
                result=monitor_paper(src,time.time(),_session_open);store.state('paper_monitor',result)
            publish_assessments(analysis_snapshot()['assessments'])
        finally:
            if src:
                close=getattr(src,'close',None)
                if close: close()

    def status(self):
        try: snapshot=analysis_snapshot()
        except Exception:
            snapshot={'outcomes':None,'candidates':[],'assessments':[],'risk':None,'paper':None,'data_error':'Trading state unavailable; counts are unknown'}
        return dict(snapshot,running=self._task is not None and not self._task.done(),phase=self.phase,
                    last_error=self.last_error,last_cycle=self.last_cycle)
