"""Account-isolated portfolio exposure, coverage and deterministic stress tests.

Dollar delta is USD P&L per 100% underlying move. Gamma P&L uses .5*gamma*dS^2.
Provider vega is per one volatility percentage point; theta per calendar day.
Unknown exposure is never counted as zero or declared safe. Paper and live separate.
"""
from __future__ import annotations
import math
import statistics
import time
from datetime import datetime, timezone
import market
from trading_quality import number,contract,quote_report,contract_report,timestamp
import trading_pricing


def correlation(rows_a,rows_b):
    def returns(rows):
        return {(rows[i-1]['t'],rows[i]['t']):rows[i]['c']/rows[i-1]['c']-1 for i in range(1,len(rows)) if rows[i-1]['c']>0}
    a,b=returns(rows_a),returns(rows_b);days=sorted(set(a)&set(b))[-252:]
    if len(days)<60: return None
    x,y=[a[d] for d in days],[b[d] for d in days]
    sx,sy=statistics.stdev(x),statistics.stdev(y)
    if sx<=0 or sy<=0: return None
    mx,my=statistics.mean(x),statistics.mean(y)
    return sum((u-mx)*(v-my) for u,v in zip(x,y))/((len(x)-1)*sx*sy)


def analyze(snapshot,quotes=None,bars=None,now=None):
    quotes=quotes or {};bars=bars or {};now=time.time() if now is None else now
    groups={};seen=set();missing_accounts=[]
    age=now-(number(snapshot.get('updated')) or 0)
    for account in snapshot.get('accounts',[]):
        if account.get('status')!='ok':
            missing_accounts.append(dict(broker=account.get('broker'),status=account.get('status')));continue
        key=(account.get('broker'),account.get('account') or account.get('bot') or account.get('slot'))
        if key in seen: continue
        seen.add(key)
        environment=account.get('environment') or ('paper' if account.get('broker')=='alpaca' else 'live')
        group=groups.setdefault(environment,dict(equity=0.0,cash=0.0,buying_power=0.0,buying_power_unknown=0,
             accounts=0,positions=[],by_underlying={},unknown_positions=0,greek_coverage=0,stress=[],issues=[]))
        group['accounts']+=1
        if age>120 or age < -5: group['issues'].append('stale_account_snapshot')
        for field in ('equity','cash','buying_power'):
            value=number(account.get(field))
            if value is None:
                if field=='buying_power':
                    group['buying_power_unknown']+=1
                    group['issues'].append('unknown_buying_power')
                else: group['issues'].append('unknown_'+field)
            else: group[field]+=value
        for position in account.get('positions',[]):
            symbol=position.get('symbol');quantity=number(position.get('qty'))
            row=dict(symbol=symbol or 'unknown',instrument=position.get('asset_class','unknown'),issues=[])
            if not symbol or quantity is None or position.get('side') not in ('long','short'):
                row['issues'].append('unknown_instrument_or_quantity');group['unknown_positions']+=1
                group['positions'].append(row);continue
            signed=quantity*(-1 if position['side']=='short' else 1)
            row['signed_quantity']=signed
            quote=quotes.get(symbol,{})
            try: parsed=contract(symbol)
            except ValueError: parsed=None
            if parsed:
                root=parsed['underlying'];row['instrument']='option'
                valid=quote_report(quote,now)['executable'] and contract_report(quote)['verified']
                mult=number(quote.get('multiplier'))
                spot=number(quote.get('spot'));iv=number(quote.get('iv'))
                if not valid or spot is None or iv is None:
                    row['issues'].append('option_exposure_unverified');group['unknown_positions']+=1
                else:
                    row.update(spot=spot,multiplier=mult)
                    greek_time=timestamp(quote.get('greeks_time'))
                    greek_values=[number(quote.get(k)) for k in ('delta','gamma','vega','theta')]
                    if greek_time is not None and -5<=now-greek_time<=120 and all(v is not None for v in greek_values):
                        delta,gamma,vega,theta=greek_values
                        row.update(delta_dollars=signed*mult*delta*spot,gamma=signed*mult*gamma,
                                   vega_per_vol_point=signed*mult*vega,theta_per_day=signed*mult*theta)
                        group['greek_coverage']+=1
                    else: row['issues'].append('greeks_missing_or_stale')
                    remaining=(datetime.fromisoformat(parsed['expiration']).date()-datetime.fromtimestamp(now,timezone.utc).date()).days
                    if remaining>=0:
                        try:
                            base=trading_pricing.lattice(spot,parsed['strike'],remaining/365,0.0,iv,0.0,parsed['type'],american=quote.get('exercise_style')!='european')
                            row['scenario_pnl']={}
                            for move,vol in ((-0.10,0.10),(0.10,0.10),(-0.20,0.20),(0.0,-0.10)):
                                sigma=max(0.01,iv+vol)
                                value=trading_pricing.lattice(spot*(1+move),parsed['strike'],remaining/365,0.0,sigma,0.0,parsed['type'],american=quote.get('exercise_style')!='european')
                                row['scenario_pnl'][f'{move:+.0%}/{vol:+.0%}']=signed*mult*(value-base)
                        except ValueError: row['issues'].append('scenario_model_invalid')
                    else: row['issues'].append('expired_position_requires_reconciliation')
            else:
                root=symbol
                if position.get('asset_class') not in ('stock','us_equity'):
                    row['issues'].append('unsupported_asset');group['unknown_positions']+=1
                else:
                    fresh=quote_report(quote,now)['executable']
                    spot=(quote['bid']+quote['ask'])/2 if fresh else number(position.get('price'))
                    row['price_source']='timestamp_checked_quote' if fresh else 'account_mark_time_unverified'
                    if not fresh: row['issues'].append('stock_mark_time_unverified')
                    if spot is None or spot<=0:
                        row['issues'].append('stock_price_unknown');group['unknown_positions']+=1
                    else:
                        row['delta_dollars']=signed*spot
                        row['scenario_pnl']={f'{move:+.0%}/{vol:+.0%}':signed*spot*move
                            for move,vol in ((-0.10,0.10),(0.10,0.10),(-0.20,0.20),(0.0,-0.10))}
            exposure=group['by_underlying'].setdefault(root,dict(known_delta_dollars=0.0,gross_delta_dollars=0.0,positions=0,unknown=0))
            exposure['positions']+=1
            if 'delta_dollars' in row:
                exposure['known_delta_dollars']+=row['delta_dollars'];exposure['gross_delta_dollars']+=abs(row['delta_dollars'])
            else: exposure['unknown']+=1
            group['positions'].append(row)
    for group in groups.values():
        group['issues']=sorted(set(group['issues']))
        group['complete']=not group['issues'] and not group['unknown_positions'] and all(not p['issues'] for p in group['positions'])
        group['known_gross_delta_dollars']=sum(x['gross_delta_dollars'] for x in group['by_underlying'].values())
        group['known_net_delta_dollars']=sum(x['known_delta_dollars'] for x in group['by_underlying'].values())
        for exposure in group['by_underlying'].values():
            exposure['gross_delta_fraction_equity']=exposure['gross_delta_dollars']/group['equity'] if group['equity']>0 else None
        group['correlated_pairs']=[]
        symbols=sorted(group['by_underlying'])
        for i,a in enumerate(symbols):
            for b in symbols[i+1:]:
                value=correlation(bars.get(a,[]),bars.get(b,[]))
                if value is not None and abs(value)>=0.8: group['correlated_pairs'].append(dict(a=a,b=b,correlation=value))
        scenario_keys={key for p in group['positions'] for key in p.get('scenario_pnl',{})}
        group['stress']=[dict(scenario=key,known_pnl=sum(p.get('scenario_pnl',{}).get(key,0.0) for p in group['positions']),
                              missing_positions=sum(key not in p.get('scenario_pnl',{}) for p in group['positions'])) for key in sorted(scenario_keys)]
    return dict(asof=now,groups=groups,unavailable_accounts=missing_accounts,complete=not missing_accounts and bool(groups) and all(g['complete'] for g in groups.values()),
                assumptions='Scenario only: zero rate and continuous yield, constant IV except named shocks. Not VaR, a forecast, or verified buying-power approval.')
