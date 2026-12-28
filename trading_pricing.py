"""CRR lattice and European BSM reference; ACT/365, decimal vol/rate/yield.

References: NYU Damodaran, Option Pricing Theory and Models, chapter 5.
Constant volatility and continuous dividend yield are explicit assumptions.
Discrete dividends, adjusted deliverables and assignment are not priced exactly.
Theoretical scenario values are not executable quotes or return probabilities.
"""
from __future__ import annotations
import math
from datetime import date
from trading_quality import number


def _inputs(spot, strike, years, rate, vol, dividend, kind):
    values = [number(v) for v in (spot,strike,years,rate,vol,dividend)]
    if any(v is None for v in values) or spot <= 0 or strike <= 0 or years < 0 or years > 10:
        raise ValueError('finite positive spot/strike and 0..10 years required')
    if not -0.2 <= rate <= 0.5 or not 0 < vol <= 5 or not 0 <= dividend <= 1 or kind not in ('call','put'):
        raise ValueError('unsupported pricing inputs')


def intrinsic(spot, strike, kind):
    return max(0.0, (spot-strike) * (1 if kind == 'call' else -1))


def european(spot, strike, years, rate, vol, dividend=0.0, kind='call'):
    _inputs(spot,strike,years,rate,vol,dividend,kind)
    if years == 0: return intrinsic(spot,strike,kind)
    d1 = (math.log(spot/strike)+(rate-dividend+vol*vol/2)*years)/(vol*math.sqrt(years))
    d2 = d1-vol*math.sqrt(years)
    normal = lambda x: (1+math.erf(x/math.sqrt(2)))/2
    if kind == 'call': return spot*math.exp(-dividend*years)*normal(d1)-strike*math.exp(-rate*years)*normal(d2)
    return strike*math.exp(-rate*years)*normal(-d2)-spot*math.exp(-dividend*years)*normal(-d1)


def lattice(spot, strike, years, rate, vol, dividend=0.0, kind='call', american=True, steps=201):
    _inputs(spot,strike,years,rate,vol,dividend,kind)
    if type(steps) is not int or not 25 <= steps <= 1001: raise ValueError('25..1001 steps required')
    if years == 0: return intrinsic(spot,strike,kind)
    dt = years/steps
    u = math.exp(vol*math.sqrt(dt)); d = 1/u
    probability = (math.exp((rate-dividend)*dt)-d)/(u-d)
    if not 0 <= probability <= 1: raise ValueError('lattice does not satisfy no-arbitrage; increase steps')
    discount = math.exp(-rate*dt)
    ratio = u*u
    low = spot*d**steps
    values = [intrinsic(low*ratio**j,strike,kind) for j in range(steps+1)]
    for level in range(steps-1,-1,-1):
        low = spot*d**level
        for j in range(level+1):
            continuation = discount*((1-probability)*values[j]+probability*values[j+1])
            values[j] = max(continuation,intrinsic(low*ratio**j,strike,kind)) if american else continuation
    return values[0]


def scenarios(quote, spot, asof, rate=0.0, dividend=0.0, shifts=(-0.10,0.0,0.10), days=(0,7), iv_shifts=(-0.10,0.0,0.10)):
    expiry = date.fromisoformat(quote['expiration'])
    remaining = (expiry-date.fromisoformat(asof)).days
    vol = number(quote.get('iv'))
    if vol is None or vol <= 0 or remaining < 0: raise ValueError('unexpired contract and observed IV required')
    rows=[]
    for elapsed in days:
        if elapsed < 0 or elapsed > remaining: continue
        for move in shifts:
            for iv_move in iv_shifts:
                sigma=vol+iv_move
                if sigma <= 0: continue
                value=lattice(spot*(1+move),quote['strike'],(remaining-elapsed)/365,rate,sigma,dividend,quote['type'],american=quote.get('exercise_style')!='european')
                rows.append(dict(underlying_change=move,elapsed_days=elapsed,iv_change=iv_move,
                                 theoretical_value=value,pnl_vs_ask_per_contract=(value-quote['ask'])*100))
    return dict(model='CRR lattice, 201 steps', exercise_style_assumption=quote.get('exercise_style') or 'american (unverified assumption)', rate_assumption=rate, continuous_yield_assumption=dividend,
                iv_source='observed provider IV', basis='ACT/365 calendar days', rows=rows,
                limitations='Constant volatility, continuous yield; no discrete-dividend precision. Model values, not fills.')
