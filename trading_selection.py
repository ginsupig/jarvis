"""Prospective, context-specific selection; abstention is a first-class result.

Local paper evidence cannot authorize live trades. Probabilities are frozen before
outcomes and checked against a contemporaneously frozen base rate using Brier loss.
"""
from __future__ import annotations
import math
import json
from contextlib import closing
import market
import statistics
from datetime import datetime,timezone
import market_research
import trading_store

MIN_BASKETS=30


def assess(strategy,regime,instrument,before,population='local_paper'):
    rows=trading_store.outcomes(strategy,regime,instrument,before,population)
    # Cluster correlated same-day entries, then purge overlapping holding intervals.
    groups={}
    for row in rows:
        day=datetime.fromtimestamp(row['created'],timezone.utc).date().isoformat()
        groups.setdefault(day,[]).append(row)
    baskets=[];selected=[];previous_end=-1.0
    for day,group in sorted(groups.items()):
        start=min(row['created'] for row in group)
        if start<=previous_end: continue
        previous_end=max(row['resolved'] for row in group)
        value=statistics.mean(row['net']/row['risk'] for row in group)
        baskets.append(dict(day=day,net=value,excess=value,stress=value))
        selected.append(group)
    stats=market_research.statistics_of(baskets)
    tested=[]
    for group in selected:
        usable=[row for row in group if row['probability'] is not None and row['baseline'] is not None]
        if usable:
            tested.append((statistics.mean((row['probability']-(row['net']>0))**2 for row in usable),
                           statistics.mean((row['baseline']-(row['net']>0))**2 for row in usable)))
    brier=statistics.mean(item[0] for item in tested) if tested else None
    base=statistics.mean(item[1] for item in tested) if tested else None
    recent=statistics.mean(row['net'] for row in baskets[-15:]) if len(baskets)>=30 else None
    drift=recent is not None and recent<=0
    overdue=0
    with closing(market._connect()) as conn:
        has_orders=conn.execute("SELECT 1 FROM sqlite_master WHERE name='paper_orders'").fetchone()
        if has_orders:
            pending=conn.execute("SELECT p.created,p.payload FROM trading_plans p JOIN paper_orders o ON o.plan=p.id WHERE p.strategy=? AND p.regime=? AND p.instrument=? AND p.created<? AND o.purpose='open' AND o.filled>0 AND NOT EXISTS (SELECT 1 FROM trading_outcomes r WHERE r.plan=p.id)",(strategy,regime,instrument,before)).fetchall()
            for row in pending:
                payload=json.loads(row['payload'])
                deadline=payload.get('exit_at') or row['created']+payload['max_hold_seconds']
                if deadline<before: overdue+=1
    reasons=[]
    if overdue: reasons.append('overdue_paper_outcomes')
    if stats['n']>=MIN_BASKETS and stats['t']==0: reasons.append('zero_variance_inference_unreliable')
    if stats['n']<MIN_BASKETS: reasons.append('insufficient_independent_prospective_samples')
    # This is an operational evidence filter, not an unadjusted significance claim.
    if stats['ci95'][0]<=0: reasons.append('positive_expectancy_not_established')
    if drift: reasons.append('recent_expectancy_nonpositive')
    if len(tested)<MIN_BASKETS or brier is None or brier>=base: reasons.append('probability_calibration_not_established')
    wins=sum(row['net']>0 for row in baskets)
    probability=(wins+1)/(len(baskets)+2)
    calibration=dict(n=len(tested),brier=brier,baseline_brier=base)
    components={key:sum(row['components'][key] for row in rows) for key in ('gross_mid','spread_cost','slippage_cost','fees')}
    return dict(action='eligible_for_paper' if not reasons else 'abstain',reasons=reasons,stats=stats,
                probability=probability,calibration=calibration,drift=drift,attribution=components,
                training_end=max((row['resolved'] for row in rows),default=None),sample_n=len(rows),
                population=population,overdue_outcomes=overdue,scope='context filter; adaptive comparisons are not proof of a trading edge')


def register_forecast(identity):
    plan=trading_store.plan(identity)
    if not plan: raise ValueError('unknown plan')
    evidence=assess(plan['strategy'],plan['regime'],plan['instrument'],plan['created'])
    all_rows=trading_store.outcomes(instrument=plan['instrument'],before=plan['created'])
    base=(sum(row['net']>0 for row in all_rows)+1)/(len(all_rows)+2)
    # Emit probabilities for evaluation even while abstaining, labelled uncalibrated.
    trading_store.forecast(identity,evidence['probability'],base,evidence['training_end'],evidence['sample_n'])
    return evidence


def choose(candidates,before):
    evaluated=[]
    for candidate in candidates:
        result=assess(candidate['strategy'],candidate['regime'],candidate['instrument'],before)
        evaluated.append(dict(candidate,result=result))
    supported=[row for row in evaluated if row['result']['action']=='eligible_for_paper']
    best=max(supported,key=lambda row:row['result']['stats']['ci95'][0]) if supported else None
    return dict(action='paper_candidate' if best else 'no_trade',selected=best,candidates=evaluated)
