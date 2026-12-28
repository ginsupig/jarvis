"""Chronology, evidence discipline, frozen rules, and independent scheduling."""
import asyncio
import math
import random
from datetime import date, datetime, timedelta, timezone
from contextlib import closing
import pytest
import market
import market_research as research


@pytest.fixture(autouse=True)
def data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv('JARVIS_DATA_DIR', str(tmp_path))
    research.init_db()
    return tmp_path


def days(n):
    value, result = date(2019,1,1), []
    while len(result) < n:
        if value.weekday() < 5: result.append(value.isoformat())
        value += timedelta(days=1)
    return result


def series(n=900, seed=1):
    rng = random.Random(seed)
    result, price = [], 100.0
    for day in days(n):
        opening = price
        price *= 1 + rng.gauss(0.0002, 0.015)
        result.append(dict(t=day,o=opening,h=max(opening,price)*1.002,
                           l=min(opening,price)*0.998,c=price,v=1000000))
    return market.Series.build('SPY', result)


def rule(**overrides):
    return research.validate(dict(title='RSI pullback', rationale='A falsifiable rebound hypothesis',
        direction='long',horizon=2,conditions=[dict(feature='rsi2',op='lte',value=50)], **overrides))


def test_student_t_tail_matches_known_cauchy_and_zero_values():
    assert research.student_tail(0, 10) == pytest.approx(0.5)
    assert research.student_tail(1, 1) == pytest.approx(0.25)
    assert research.student_tail(2, 1) == pytest.approx(0.5-math.atan(2)/math.pi)
    assert research.student_tail(-2, 1) == pytest.approx(0.5+math.atan(2)/math.pi)
    assert research.student_tail(2.22813885,10) == pytest.approx(0.025, abs=1e-7)


@pytest.mark.parametrize('patch', [
    {'python': 'execute something'}, {'horizon': True}, {'horizon': 100},
    {'direction': 'buy_now'},
    {'conditions': [dict(feature='__import__',op='lt',value=1)]},
    {'conditions': [dict(feature='rsi2',op='lte',value=float('nan'))]},
    {'conditions': [dict(feature=['rsi2'],op='lte',value=10)]},
])
def test_only_bounded_numeric_rules_are_accepted(patch):
    original = rule()
    with pytest.raises(ValueError): research.validate(dict(original, **patch))


def test_naming_the_same_rule_again_is_not_a_new_trial():
    original = rule()
    renamed = dict(original,title='A new title',rationale='Different words')
    assert research.fingerprint(original) == research.fingerprint(research.validate(renamed))
    data = series()
    universe = {'SPY': data}
    calendar = {day:i for i,day in enumerate(data.days)}
    first = research.register(original,'seed',universe,data.days[-1],calendar,'hash')
    assert first
    assert research.register(renamed,'local_model',universe,data.days[-1],calendar,'hash') is None
    assert len(research.registry()) == 1


def test_future_data_cannot_change_an_earlier_signal_or_frozen_screen():
    data = series()
    cutoff = data.days[700]
    calendar = {day:i for i,day in enumerate(data.days)}
    before_signal = research.fires(rule(),data,500)
    before = research.historical_screen(rule(), {'SPY':data}, cutoff, calendar)
    for i in range(701,len(data.c)):
        data.c[i] *= 5
        data.o[i] *= 5
    # Rebuild all indicators as a provider refresh would.
    rows = [dict(t=day,o=data.o[i],h=max(data.o[i],data.c[i])*1.01,
                 l=min(data.o[i],data.c[i])*0.99,c=data.c[i],v=data.v[i]) for i,day in enumerate(data.days)]
    changed = market.Series.build('SPY',rows)
    assert research.fires(rule(),changed,500) == before_signal
    after = research.historical_screen(rule(), {'SPY':changed}, cutoff, calendar)
    assert after == before


def test_discovery_outcomes_are_purged_at_the_split():
    data = series()
    calendar = {day:i for i,day in enumerate(data.days)}
    result = research.historical_screen(rule(),{'SPY':data},data.days[-1],calendar)
    split = calendar[result['split_day']]
    assert all(calendar[row['day']]+2 < split for row in result['historical_baskets']['discovery'])
    assert all(calendar[row['day']] >= split for row in result['historical_baskets']['validation'])


def test_same_day_symbols_and_overlapping_horizons_do_not_inflate_samples():
    calendar = {day:i for i,day in enumerate(days(10))}
    dates = list(calendar)
    observations = [dict(day=dates[i],net=0.01,excess=0.005,stress=0.009)
                    for i in (0,0,1,2,3,4,6)]
    result = research.baskets(observations,calendar,2)
    assert [row['day'] for row in result] == [dates[0],dates[3],dates[6]]


def test_entry_is_next_open_and_cost_stress_is_real():
    data = series()
    result = research.trade(rule(),data,300,0)
    gross = data.c[302]/data.o[301]-1
    assert result['entry_day'] == data.days[301]
    assert result['net'] == pytest.approx(gross-research.COST)
    assert result['stress'] == pytest.approx(gross-2*research.COST)


def test_forward_signals_must_exist_before_their_outcomes_are_available():
    data = series()
    calendar = {day:i for i,day in enumerate(data.days)}
    identity = research.register(rule(),'seed',{'SPY':data},data.days[-1],calendar,'hash')
    with closing(market._connect()) as conn, conn:
        conn.execute("UPDATE research_hypotheses SET status='watching' WHERE id=?", (identity,))
    research.advance({'SPY':data},data.days[-1],calendar,'2099-01-01')
    with closing(market._connect()) as conn:
        assert conn.execute('SELECT COUNT(*) FROM research_signals').fetchone()[0] == 0


def test_alpha_budget_cannot_reset_by_renaming_or_hiding_losers():
    data = series()
    calendar = {day:i for i,day in enumerate(data.days)}
    for spec in list(research.candidate_specs())[:4]:
        research.register(spec,'systematic',{'SPY':data},data.days[-1],calendar,'hash')
    rows = research.registry()
    assert sum(row['evidence']['alpha'] for row in rows) < 0.05
    assert rows[-1]['evidence']['alpha'] < rows[0]['evidence']['alpha']


def seed_cache(data):
    market.save_bars('1Day', [('SPY',day,data.o[i],data.h[i],data.l[i],data.c[i],data.v[i])
                             for i,day in enumerate(data.days)])
    market.set_state('studied_day',data.days[-1])


@pytest.mark.asyncio
async def test_cycle_runs_once_per_completed_day_without_a_model_or_network():
    class Offline:
        enabled = False
    data = series()
    seed_cache(data)
    clock = lambda: datetime.fromisoformat(data.days[-1]+'T22:00:00+00:00')
    engine = research.ResearchEngine(Offline(),clock=clock)
    await engine.cycle()
    first = research.summary()
    assert first['total'] == 6
    assert first['counts'].get('confirmed',0) == 0
    await engine.cycle()
    assert research.summary() == first


@pytest.mark.asyncio
async def test_model_only_receives_discovery_and_never_historical_validation():
    class Proposer:
        enabled = True
        async def chat_json(self,system,user,**kwargs):
            assert 'training_end_exclusive' in user
            assert 'validation_folds' not in user and 'historical_baskets' not in user
            return {'hypotheses':[dict(rule(),title='Model idea')]}
    data = series()
    seed_cache(data)
    engine = research.ResearchEngine(Proposer(),clock=lambda: datetime.fromisoformat(data.days[-1]+'T22:00:00+00:00'))
    await engine.cycle()
    assert any(row['source']=='local_model' for row in research.registry())


def test_partial_or_future_bars_do_not_enter_completed_data():
    data = series()
    seed_cache(data)
    cutoff = data.days[-2]
    market.set_state('studied_day',cutoff)
    loaded = research.load_completed(data.days[-1])
    assert loaded[1]['SPY'].days[-1] == cutoff
    assert research.load_completed('2010-01-01') is None


@pytest.mark.parametrize("positive", [True, False])
def test_forward_decision_requires_full_frozen_sample_and_is_immutable(positive):
    import json
    data = series()
    calendar = {day:i for i,day in enumerate(data.days)}
    identity = research.register(rule(), 'seed', {'SPY':data}, data.days[-1], calendar, 'hash')
    with closing(market._connect()) as conn, conn:
        conn.execute("UPDATE research_hypotheses SET status='watching' WHERE id=?", (identity,))
        for i in range(29):
            value = (0.02 if positive else -0.02) + (i % 3)*0.001
            conn.execute('INSERT INTO research_signals (hypothesis,symbol,day,net,excess,stress) VALUES (?,?,?,?,?,?)',
                         (identity,'SPY',data.days[210+i*3],value,value,value-0.001))
    research.advance({'SPY':data},data.days[-1],calendar,'2099-01-01')
    assert research.registry()[0]['status'] == 'watching'
    with closing(market._connect()) as conn, conn:
        value = 0.021 if positive else -0.019
        conn.execute('INSERT INTO research_signals (hypothesis,symbol,day,net,excess,stress) VALUES (?,?,?,?,?,?)',
                     (identity,'SPY',data.days[297],value,value,value-0.001))
    research.advance({'SPY':data},data.days[-1],calendar,'2099-01-01')
    result = research.registry()[0]
    assert result['status'] == ('confirmed' if positive else 'rejected')
    assert result['evidence']['forward_decision']['sample_n'] == 30
    frozen = result['evidence']['forward']
    data.c = [value*2 for value in data.c]
    research.advance({'SPY':data},data.days[-1],calendar,'2099-01-01')
    assert research.registry()[0]['evidence']['forward'] == frozen


@pytest.mark.asyncio
async def test_research_tool_fences_model_text_and_taints_turn(monkeypatch):
    import server
    monkeypatch.setattr(server.research_engine, 'status', lambda: {'total': 0, 'hypotheses': []})
    answer = await server.tool_market_brief({'research_only': True})
    assert 'untrusted' in answer.lower()
    assert 'market_brief' in server.TAINTING_TOOLS
    assert 'market_brief' not in server.TAINT_EXEMPT_TOOLS
