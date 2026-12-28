"""Numerical references, missing-data discipline, chronology and cash invariants."""
import asyncio
import json
import math
from contextlib import closing
from datetime import date,datetime,timedelta,timezone
import httpx
import pytest
import market
import options
import trading_quality as quality
import trading_pricing as pricing
import trading_store as store
import trading_events as events
import trading_selection as selection
import portfolio_risk as risk
import paper_gateway as paper
import trading_service as service

NOW=datetime(2026,11,9,15,tzinfo=timezone.utc).timestamp()
CALL='SPY261218C00100000'
CALL2='SPY261218C00105000'


@pytest.fixture(autouse=True)
def initialized():
    paper.init_db();events.init_db()


def quote(symbol=CALL,now=NOW,**overrides):
    result=dict(symbol=symbol,bid=1.90,ask=2.0,mid=1.95,bid_time=now,ask_time=now,
        feed='opra',bid_size=20,ask_size=20,multiplier=100,multiplier_verified=True,deliverable_verified=True,
        expiration='2026-12-18',type='call',strike=100.0,exercise_style='american',settlement='physical',
        delta=0.5,gamma=0.02,vega=0.1,theta=-0.04,greeks_time=now,spot=100.0,iv=0.2,tradable=True)
    result.update(overrides)
    return result


def plan(now=NOW,instrument='option',**overrides):
    payload=dict(legs=[dict(symbol=CALL,side='buy')],limit_price=2.20,risk_per_unit=220.0,
        max_hold_seconds=86400,underlying_stop=95.0,underlying_target=110.0,
        underlying_entry=100.0,entry_kind='market')
    if instrument=='stock': payload.update(legs=[dict(symbol='SPY',side='buy')],limit_price=101,risk_per_unit=101)
    if instrument=='debit_spread':payload.update(legs=[dict(symbol=CALL,side='buy'),dict(symbol=CALL2,side='sell')],limit_price=1.5,risk_per_unit=150)
    payload.update(overrides)
    return store.register('SPY',instrument,'swing:market','uptrend',payload,now)


def cover(now=NOW,records=None):
    for kind in ('earnings','dividend','split'):
        events.ingest('SPY',kind,'2026-11-09','2027-01-01',(records or {}).get(kind,[]),'https://example.com/issuer-evidence',now)


@pytest.mark.parametrize('patch,issue',[
    ({'bid':float('nan')},'invalid_bid_ask'),({'ask':1},'invalid_bid_ask'),
    ({'bid_time':None},'missing_quote_time'),({'ask_time':NOW+10},'future_quote'),
    ({'bid_time':NOW-61},'stale_quote'),({'feed':'indicative'},'unverified_or_indicative_feed'),
    ({'ask':3},'wide_spread'),({'ask_size':None},'missing_displayed_size')])
def test_quote_quality_fails_closed(patch,issue):
    result=quality.quote_report(quote(**patch),NOW,require_size=True)
    assert not result['executable'] and issue in result['issues']


def test_timestamp_units_and_ambiguous_local_time():
    assert quality.timestamp(NOW*1000)==NOW
    assert quality.timestamp('2026-11-09T15:00:00Z')==NOW
    assert quality.timestamp('2026-11-09T15:00:00') is None
    assert quality.number(True) is None


def test_standard_contract_metadata_is_not_guessed():
    assert quality.contract_report(quote())['verified']
    assert not quality.contract_report(quote(multiplier_verified=False))['verified']
    assert not quality.contract_report(quote(strike=101))['verified']
    with pytest.raises(ValueError):quality.contract('SPY1261218C00100000')


@pytest.mark.parametrize('kind,expected',[('call',10.450583572185565),('put',5.573526022256971)])
def test_bsm_numerical_reference_and_lattice_convergence(kind,expected):
    assert pricing.european(100,100,1,0.05,0.2,kind=kind)==pytest.approx(expected,abs=1e-10)
    assert pricing.lattice(100,100,1,0.05,0.2,kind=kind,american=False,steps=501)==pytest.approx(expected,abs=0.005)


def test_american_put_exercise_and_expiry_payoff():
    european=pricing.european(80,100,1,0.05,0.2,kind='put')
    american=pricing.lattice(80,100,1,0.05,0.2,kind='put')
    assert american>=max(20,european)
    assert pricing.lattice(110,100,0,0,0.2)==10
    assert pricing.lattice(90,100,0,0,0.2,kind='put')==10


def test_call_put_parity_and_volatility_monotonicity():
    call=pricing.european(100,100,0.5,0.03,0.25,0.02)
    put=pricing.european(100,100,0.5,0.03,0.25,0.02,'put')
    assert call-put==pytest.approx(100*math.exp(-0.02*0.5)-100*math.exp(-0.03*0.5))
    assert pricing.lattice(100,100,0.5,0.03,0.4)>pricing.lattice(100,100,0.5,0.03,0.2)


@pytest.mark.parametrize('patch',[{'spot':float('nan')},{'spot':0},{'vol':0},{'kind':'bad'},{'years':-1}])
def test_pricing_rejects_invalid_inputs(patch):
    args=dict(spot=100,strike=100,years=1,rate=0.05,vol=0.2);args.update(patch)
    with pytest.raises(ValueError):pricing.lattice(**args)


def test_scenario_values_are_full_repricing_not_fixed_greeks():
    result=pricing.scenarios(quote(),100,'2026-11-09',days=(0,7))
    assert len(result['rows'])==18
    assert result['rate_assumption']==0
    assert 'not fills' in result['limitations']
    at_zero=next(r for r in result['rows'] if r['underlying_change']==0 and r['elapsed_days']==0 and r['iv_change']==0)
    assert at_zero['theoretical_value']==pytest.approx(pricing.lattice(100,100,39/365,0,0.2))


def test_bar_integrity_order_dates_and_staleness():
    row=dict(t='2026-11-06',o=100,h=101,l=99,c=100,v=100)
    assert quality.bars_report([row],'2026-11-06')['valid']
    assert not quality.bars_report([row,row])['valid']
    assert not quality.bars_report([dict(row,h=98)])['valid']
    assert not quality.bars_report([row],'2026-11-09')['valid']


def test_event_coverage_is_unknown_until_attested_and_expires():
    assert not events.calendar('SPY','2026-11-09','2026-11-10',NOW)['complete']
    cover()
    assert events.calendar('SPY','2026-11-09','2026-11-10',NOW)['complete']
    assert not events.calendar('SPY','2026-11-09','2026-11-10',NOW+86401)['complete']
    assert not events.calendar('SPY','2026-11-09','2026-11-10',NOW-1)['complete']


def test_event_corrections_do_not_rewrite_historical_knowledge():
    cover(records={'earnings':[{'day':'2026-11-10'}]})
    events.ingest('SPY','earnings','2026-11-09','2027-01-01',[{'day':'2026-11-12'}],'https://example.com/issuer-evidence',NOW+100)
    before=events.calendar('SPY','2026-11-09','2026-11-15',NOW+50)
    after=events.calendar('SPY','2026-11-09','2026-11-15',NOW+150)
    assert before['events'][0]['day']=='2026-11-10'
    assert after['events'][0]['day']=='2026-11-12'


def test_assignment_and_expiration_are_explicit():
    cover(records={'dividend':[{'day':'2026-11-10','amount':3.0}]})
    result=events.lifecycle(quote(), 'sell',100,'2026-11-09','2026-12-18',NOW)
    assert 'early_assignment_possible' in result['warnings']
    assert 'elevated_early_assignment_exposure' in result['warnings']
    assert 'expiration_inside_holding_period' in result['warnings']


def test_event_provider_entitlement_failure_never_becomes_empty_coverage(monkeypatch):
    monkeypatch.setenv('FINNHUB_API_KEY','test-secret')
    client=httpx.Client(transport=httpx.MockTransport(lambda request:httpx.Response(403)))
    result=events.refresh_finnhub(['SPY'],'2026-11-09','2027-01-01',client)
    assert len(result['failed'])==3
    assert not events.calendar('SPY','2026-11-09','2026-11-10')['complete']


def test_exact_legs_full_debit_risk_and_finite_values_required():
    with pytest.raises(ValueError):plan(risk_per_unit=1)
    with pytest.raises(ValueError):plan(limit_price=float('nan'))
    with pytest.raises(ValueError):plan(legs=[dict(symbol='QQQ261218C00100000',side='buy')])
    with pytest.raises(ValueError):plan(instrument='debit_spread',legs=[dict(symbol=CALL2,side='buy'),dict(symbol=CALL,side='sell')])


def test_forecast_cannot_train_on_future_and_is_frozen():
    identity=plan()
    with pytest.raises(ValueError):store.forecast(identity,0.8,0.5,NOW,10)
    store.forecast(identity,0.6,0.5,NOW-1,10)
    store.forecast(identity,0.99,0.5,NOW-1,10)
    with closing(market._connect()) as conn:
        assert conn.execute('SELECT probability FROM trading_forecasts WHERE plan=?',(identity,)).fetchone()[0]==0.6


def test_outcome_must_reconcile_and_cannot_be_revised():
    identity=plan()
    components=dict(gross_mid=10.0,spread_cost=2.0,slippage_cost=1.0,fees=1.3)
    with pytest.raises(ValueError):store.resolve(identity,'local_paper',10,220,components,NOW+1)
    assert store.resolve(identity,'local_paper',5.7,220,components,NOW+1)
    assert not store.resolve(identity,'local_paper',5.7,220,components,NOW+2)
    assert not store.outcomes(before=NOW)
    assert len(store.outcomes(before=NOW+2))==1


def test_paper_approval_idempotency_full_risk_cap_and_unknown_events():
    identity=plan()
    with pytest.raises(ValueError):paper.submit(identity,1,False,NOW)
    with pytest.raises(ValueError):paper.submit(identity,3,True,NOW)
    order=paper.submit(identity,1,True,NOW)
    assert paper.submit(identity,1,True,NOW)==order
    assert paper.snapshot()['reserved_cash']==pytest.approx(220.65)
    result=paper.process(order,{CALL:quote(now=NOW+2)},NOW+2,True)
    assert result['reason']=='event_coverage_unknown'


def test_paper_fills_require_future_quotes_verified_open_and_liquidity():
    cover();identity=plan();order=paper.submit(identity,1,True,NOW)
    assert paper.process(order,{CALL:quote()},NOW+2,True)['reason']=='quote_predates_order_or_latency'
    assert paper.process(order,{CALL:quote(now=NOW+2)},NOW+2,False)['reason']=='market_not_verified_open'
    assert paper.process(order,{CALL:quote(now=NOW+2,ask_size=1)},NOW+2,True)['reason']=='displayed_liquidity'
    result=paper.process(order,{CALL:quote(now=NOW+2)},NOW+2,True)
    assert result['filled']==1
    assert paper.process(order,{CALL:quote(now=NOW+2)},NOW+2,True)['filled']==0


def test_paper_partial_fill_does_not_reuse_same_quote():
    cover();identity=plan(limit_price=1.0,risk_per_unit=100);order=paper.submit(identity,3,True,NOW)
    q=quote(now=NOW+2,bid=.8,ask=.85,mid=.825,ask_size=4)
    assert paper.process(order,{CALL:q},NOW+2,True)['filled']==1
    assert paper.process(order,{CALL:q},NOW+2,True)['reason']=='quote_already_consumed'
    q.update(bid_time=NOW+3,ask_time=NOW+3)
    assert paper.process(order,{CALL:q},NOW+3,True)['filled']==1


def test_option_round_trip_cash_attribution_and_restart_reconciliation():
    cover();identity=plan();order=paper.submit(identity,1,True,NOW)
    paper.process(order,{CALL:quote(now=NOW+2)},NOW+2,True)
    closing=paper.close(identity,NOW+5)
    assert paper.process(closing,{CALL:quote(now=NOW+7,bid=2.90,ask=3.0,mid=2.95)},NOW+7,True)['filled']==1
    rows=store.outcomes();assert len(rows)==1
    assert rows[0]['net']==pytest.approx(86.7)
    assert rows[0]['components']==pytest.approx(dict(gross_mid=100,spread_cost=10,slippage_cost=2,fees=1.3))
    assert paper.snapshot()['cash']==pytest.approx(100086.7)
    assert paper.reconcile()['consistent']
    assert paper.reconcile()['recovered_outcomes']==0


def test_atomic_vertical_cannot_fill_only_one_leg():
    cover();identity=plan(instrument='debit_spread');order=paper.submit(identity,1,True,NOW)
    a=quote(now=NOW+2)
    b=quote(CALL2,now=NOW+2,strike=105,bid=.95,ask=1.0,mid=.975,ask_size=0)
    assert paper.process(order,{CALL:a},NOW+2,True)['filled']==0
    assert paper.process(order,{CALL:a,CALL2:b},NOW+2,True)['filled']==0
    b['ask_size']=20
    assert paper.process(order,{CALL:a,CALL2:b},NOW+2,True)['filled']==1
    assert paper.snapshot()['cash']==pytest.approx(99891.7)


def test_halt_cancels_entries_but_does_not_stop_exits():
    cover();identity=plan();order=paper.submit(identity,1,True,NOW)
    paper.process(order,{CALL:quote(now=NOW+2)},NOW+2,True)
    closing=paper.close(identity,NOW+5);paper.halt(True)
    assert paper.process(closing,{CALL:quote(now=NOW+7)},NOW+7,True)['filled']==1
    with pytest.raises(ValueError):paper.submit(plan(now=NOW+8),1,True,NOW+8)


def test_cash_corruption_halts_new_paper_entries():
    with closing(market._connect()) as conn,conn:conn.execute('UPDATE paper_cash SET cash=cash+1')
    assert not paper.reconcile()['consistent'] and paper.halted()


def test_portfolio_separates_paper_live_deduplicates_and_flags_unknowns():
    position=dict(symbol='SPY',asset_class='stock',qty=10,side='long',price=100)
    a=dict(broker='alpaca',account='A',status='ok',equity=10000,cash=9000,buying_power=9000,positions=[position])
    b=dict(a,broker='tradier',account='B',positions=[dict(position,side='short')])
    snap=dict(updated=NOW,accounts=[a,a,b,dict(b,status='unreachable')])
    result=risk.analyze(snap,now=NOW)
    assert result['groups']['paper']['equity']==10000
    assert result['groups']['paper']['known_net_delta_dollars']==1000
    assert result['groups']['live']['known_net_delta_dollars']==-1000
    assert not result['complete'] and len(result['unavailable_accounts'])==1


def test_missing_option_greeks_never_count_as_zero_risk():
    position=dict(symbol=CALL,asset_class='option',qty=1,side='short',price=2)
    snap=dict(updated=NOW,accounts=[dict(broker='alpaca',account='A',status='ok',equity=10000,cash=10000,buying_power=10000,positions=[position])])
    missing=risk.analyze(snap,now=NOW)
    assert not missing['complete'] and missing['groups']['paper']['unknown_positions']==1
    result=risk.analyze(snap,{CALL:quote()},now=NOW)
    assert result['groups']['paper']['known_net_delta_dollars']==-5000
    assert result['groups']['paper']['positions'][0]['vega_per_vol_point']==-10


def test_no_prospective_history_means_abstain():
    result=selection.assess('swing:market','uptrend','option',NOW)
    assert result['action']=='abstain' and result['stats']['n']==0
    assert selection.choose([dict(strategy='swing:market',regime='uptrend',instrument='option')],NOW)['action']=='no_trade'


def test_many_correlated_trades_same_day_do_not_make_thirty_samples():
    for i in range(40):
        identity=plan(now=NOW+i)
        store.resolve(identity,'local_paper',10,220,dict(gross_mid=12,spread_cost=1,slippage_cost=.5,fees=.5),NOW+100+i)
    result=selection.assess('swing:market','uptrend','option',NOW+200)
    assert result['stats']['n']==1 and result['action']=='abstain'


def test_stock_results_cannot_establish_option_expectancy():
    identity=plan(instrument='stock')
    store.resolve(identity,'local_paper',10,101,dict(gross_mid=12,spread_cost=1,slippage_cost=.5,fees=.5),NOW+1)
    assert selection.assess('swing:market','uptrend','option',NOW+2)['sample_n']==0


@pytest.mark.asyncio
async def test_server_routes_and_read_only_record_fence():
    import server
    assert any(route.path=='/api/trading' for route in server.app.routes)
    result=await server.api_trading()
    assert result['paper']['mode']=='local_paper_only'
    assert 'trade_record' in server.TAINTING_TOOLS and 'trade_record' not in server.TAINT_EXEMPT_TOOLS
    assert 'session-output' in await server.tool_trade_record({'detailed':True})


@pytest.mark.asyncio
async def test_engine_stops_cleanly_without_network(monkeypatch):
    engine=service.TradingEngine(interval=0.01)
    calls=[];monkeypatch.setattr(engine,'cycle',lambda:calls.append(True))
    await engine.start()
    for _ in range(100):
        if calls:break
        await asyncio.sleep(.01)
    await engine.stop()
    assert calls and not engine.status()['running']



def test_approval_retries_are_idempotent_but_cannot_change_quantity():
    identity=plan();order=paper.submit(identity,1,True,NOW)
    assert paper.submit(identity,1,True,NOW+1000)==order
    with pytest.raises(ValueError):paper.submit(identity,2,True,NOW+1)


def test_displayed_liquidity_is_shared_across_orders():
    cover();a=plan();b=plan(now=NOW+0.1)
    first=paper.submit(a,1,True,NOW+0.1);second=paper.submit(b,1,True,NOW+0.1)
    q=quote(now=NOW+2,ask_size=4)
    assert paper.process(first,{CALL:q},NOW+2,True)['filled']==1
    assert paper.process(second,{CALL:q},NOW+2,True)['reason']=='displayed_liquidity'


def test_quote_identity_cannot_substitute_a_different_contract():
    cover();identity=plan();order=paper.submit(identity,1,True,NOW)
    wrong=quote(CALL2,now=NOW+2,strike=105)
    assert paper.process(order,{CALL:wrong},NOW+2,True)['reason']=='quote_quality'
    with pytest.raises(ValueError):store.observe(identity,{CALL:wrong},NOW+2)


def test_cancelled_partial_exit_can_resume_without_duplicate_fills():
    cover();identity=plan(limit_price=1,risk_per_unit=100)
    opening=paper.submit(identity,2,True,NOW)
    q=quote(now=NOW+2,bid=.8,ask=.85,mid=.825)
    assert paper.process(opening,{CALL:q},NOW+2,True)['filled']==2
    closing=paper.close(identity,NOW+3)
    q.update(bid_time=NOW+5,ask_time=NOW+5,bid_size=4)
    assert paper.process(closing,{CALL:q},NOW+5,True)['filled']==1
    paper.cancel(closing)
    assert paper.close(identity,NOW+6)==closing
    q.update(bid_time=NOW+8,ask_time=NOW+8)
    assert paper.process(closing,{CALL:q},NOW+8,True)['filled']==1
    assert len(store.outcomes())==1 and paper.reconcile()['consistent']


def test_nonoverlap_filter_removes_correlated_holding_intervals():
    for i in range(35):
        created=NOW+i*86400
        identity=plan(now=created)
        store.resolve(identity,'local_paper',10,220,dict(gross_mid=12,spread_cost=1,slippage_cost=.5,fees=.5),created+10*86400)
    result=selection.assess('swing:market','uptrend','option',NOW+100*86400)
    assert result['stats']['n']==4


def test_positive_control_selection_and_deterioration_are_reachable():
    for i in range(30):
        created=NOW+i*2*86400
        identity=plan(now=created)
        store.forecast(identity,0.8,0.5,None,0)
        value=10+(i%3)
        store.resolve(identity,'local_paper',value,220,dict(gross_mid=value+2,spread_cost=1,slippage_cost=.5,fees=.5),created+3600)
    evidence=selection.assess('swing:market','uptrend','option',NOW+61*86400)
    assert evidence['action']=='eligible_for_paper'
    assert evidence['calibration']['brier']==pytest.approx(0.04)
    for i in range(30,60):
        created=NOW+i*2*86400
        identity=plan(now=created)
        store.forecast(identity,0.8,0.5,None,0)
        store.resolve(identity,'local_paper',-20,220,dict(gross_mid=-18,spread_cost=1,slippage_cost=.5,fees=.5),created+3600)
    evidence=selection.assess('swing:market','uptrend','option',NOW+121*86400)
    assert evidence['drift'] and evidence['action']=='abstain'


def test_provider_preserves_tradier_quote_timestamp_and_contract_units():
    def handler(request):
        assert request.method=='GET'
        return httpx.Response(200,json={'quotes':{'quote':dict(symbol=CALL,bid=1.9,ask=2.0,
            bid_date=NOW*1000,ask_date=NOW*1000,bidsize=10,asksize=20,contract_size=100,
            greeks={'delta':0.5,'mid_iv':0.2,'updated_at':'2026-11-09T15:00:00Z'})}})
    client=httpx.Client(transport=httpx.MockTransport(handler))
    src=options.TradierChains('secret',client)
    q=src.quotes([CALL])[CALL]
    assert q['bid_time']==NOW and q['ask_size']==20 and q['multiplier']==100
    assert quality.quote_report(q,NOW,require_size=True)['executable']
    assert not quality.contract_report(q)['verified']  # share size alone is not exact deliverable evidence


def test_alpaca_indicative_cannot_become_executable_by_recent_timestamp(monkeypatch):
    monkeypatch.setenv('JARVIS_OPTIONS_ALPACA_FEED','indicative')
    def handler(request):
        if '/trades/latest' in request.url.path:return httpx.Response(200,json={'trade':{'p':100}})
        assert request.url.params['feed']=='indicative'
        return httpx.Response(200,json={'snapshots':{CALL:{'latestQuote':{'bp':1.9,'ap':2.0,'bs':10,'as':20,'t':'2026-11-09T15:00:00Z'},'impliedVolatility':0.2}}})
    src=options.AlpacaChains('key','secret',httpx.Client(transport=httpx.MockTransport(handler)))
    q=src.quotes([CALL])[CALL]
    assert not quality.quote_report(q,NOW)['executable']
    assert not quality.contract_report(q)['verified']


def test_old_option_close_is_not_reconstructed_from_current_quotes():
    result=options.record_day('2001-01-01')
    assert result['recorded']==0 and 'cannot be reconstructed' in result['why']


def test_new_paper_mutations_reject_cross_origin_and_bool_quantity():
    from fastapi.testclient import TestClient
    import server
    client=TestClient(server.app)
    identity=plan(now=__import__('time').time())
    response=client.post('/api/trading/paper/orders',headers={'Origin':'http://evil.example'},json=dict(plan_id=identity,quantity=1,approved=True,exploration=True))
    assert response.status_code==403
    response=client.post('/api/trading/paper/orders',headers={'Origin':'http://localhost:5173'},json=dict(plan_id=identity,quantity=True,approved=True,exploration=True))
    assert response.status_code==422


def test_new_paper_exploration_is_explicit_and_no_live_endpoint_exists():
    from fastapi.testclient import TestClient
    import server
    client=TestClient(server.app);identity=plan(now=__import__('time').time())
    headers={'Origin':'http://localhost:5173'}
    response=client.post('/api/trading/paper/orders',headers=headers,json=dict(plan_id=identity,quantity=1,approved=True))
    assert response.status_code==400
    response=client.post('/api/trading/paper/orders',headers=headers,json=dict(plan_id=identity,quantity=1,approved=True,exploration=True))
    assert response.status_code==200 and response.json()['mode']=='local_paper_only'
    assert not any('/api/trading/live' in route.path for route in server.app.routes)



def test_monitor_uses_observation_time_after_fetch_and_recovers_on_restart():
    cover();identity=plan();order=paper.submit(identity,1,True,NOW)
    class Source:
        def quotes(self,symbols):
            return {CALL:quote(now=NOW+2),'SPY':quote('SPY',now=NOW+2,bid=99.99,ask=100.01)}
    result=service.monitor_paper(Source(),NOW,True,clock=lambda:NOW+2)
    assert result['watched']==1
    with closing(market._connect()) as conn:
        assert conn.execute('SELECT filled FROM paper_orders WHERE id=?',(order,)).fetchone()[0]==1
    assert paper.reconcile()['consistent']


def test_same_underlying_book_concentration_cap_applies_across_orders():
    for i in range(4):paper.submit(plan(now=NOW+i),1,True,NOW+i)
    with pytest.raises(ValueError,match='concentration'):
        paper.submit(plan(now=NOW+5),1,True,NOW+5)


def test_forward_option_outcome_does_not_mix_broker_paper_or_future_records():
    identity=plan()
    store.resolve(identity,'broker_paper',10,220,dict(gross_mid=12,spread_cost=1,slippage_cost=.5,fees=.5),NOW+1)
    assert selection.assess('swing:market','uptrend','option',NOW+2)['sample_n']==0
    assert len(store.outcomes(population='broker_paper'))==1


def test_new_paper_api_requires_a_real_boolean_approval():
    import server
    from pydantic import ValidationError
    with pytest.raises(ValidationError):server.PaperApproval(plan_id='x',quantity=1,approved='yes')



def metadata_row(**overrides):
    row=dict(symbol=CALL,root_symbol='SPY',underlying_symbol='SPY',expiration_date='2026-12-18',
        type='call',strike_price='100',multiplier='100',size='100',style='american',tradable=True,
        deliverables=[dict(type='equity',symbol='SPY',amount='100',delayed_settlement=False)])
    row.update(overrides);return row


@pytest.mark.parametrize('patch',[
    {'multiplier':None},{'deliverables':None},{'deliverables':[]},{'root_symbol':'SPY1'},
    {'deliverables':[dict(type='cash',symbol='USD',amount='100',delayed_settlement=False)]},
    {'deliverables':[dict(type='equity',symbol='SPY',amount='50',delayed_settlement=False)]},
    {'deliverables':[dict(type='equity',symbol='SPY',amount='100',delayed_settlement=True)]}])
def test_adjusted_or_ambiguous_deliverables_fail_closed(patch):
    import trading_contracts
    with pytest.raises(ValueError):trading_contracts.parse_metadata(metadata_row(**patch))


def test_contract_enrichment_uses_exact_documented_deliverables_and_get_only():
    import trading_contracts
    def handler(request):
        assert request.method=='GET'
        assert request.url.host=='paper-api.alpaca.markets'
        assert request.url.params['show_deliverables']=='true'
        return httpx.Response(200,json={'option_contracts':[metadata_row()]})
    client=httpx.Client(transport=httpx.MockTransport(handler))
    quotes={CALL:quote(multiplier_verified=False,deliverable_verified=False)}
    result=trading_contracts.enrich(quotes,client,('key','secret'))
    assert result['verified']==1
    assert quality.contract_report(quotes[CALL])['verified']
    assert quotes[CALL]['settlement']=='physical'


def test_contract_enrichment_unavailable_does_not_guess_deliverables():
    import trading_contracts
    quotes={CALL:quote(multiplier_verified=False,deliverable_verified=False)}
    assert trading_contracts.enrich(quotes,credentials=('',''))['missing']==[CALL]
    assert not quality.contract_report(quotes[CALL])['verified']



def test_paper_cannot_fill_nontradable_option():
    cover();identity=plan();order=paper.submit(identity,1,True,NOW)
    result=paper.process(order,{CALL:quote(now=NOW+2,tradable=False)},NOW+2,True)
    assert result['reason']=='contract_not_verified_tradable'


def test_forecast_cannot_be_added_after_the_result_is_known():
    identity=plan()
    store.resolve(identity,'local_paper',10,220,dict(gross_mid=12,spread_cost=1,slippage_cost=.5,fees=.5),NOW+1)
    with pytest.raises(ValueError,match='after resolution'):store.forecast(identity,0.99,0.5,NOW-1,0)


def test_execution_assumptions_are_frozen_per_plan():
    identity=plan()
    policy=store.plan(identity)['payload']['execution_policy']
    assert policy['option_fee_per_leg_side']==0.65
    assert policy['displayed_size_participation']==0.25
    assert policy['version']=='paper-v1'



def test_day_trade_requires_verified_close_and_cannot_open_after_deadline():
    cover();identity=plan(style='day')
    order=paper.submit(identity,1,True,NOW)
    assert paper.process(order,{CALL:quote(now=NOW+2)},NOW+2,True)['reason']=='holding_calendar_unknown'
    identity=plan(now=NOW+3,style='day',exit_at=NOW+4)
    order=paper.submit(identity,1,True,NOW+3)
    assert paper.process(order,{CALL:quote(now=NOW+5)},NOW+5,True)['reason']=='holding_deadline_passed'


def test_calendar_deadline_honors_early_close_and_dst(monkeypatch):
    class Calendar:
        def calendar(self,start,end):return [dict(date='2026-11-09',open='09:30',close='13:00')]
        def close(self):pass
    monkeypatch.setattr(market.MarketEngine,'_default_client',staticmethod(lambda:Calendar()))
    expected=datetime(2026,11,9,17,55,tzinfo=timezone.utc).timestamp()
    assert service.calendar_deadline(NOW,1)==expected


def test_assessment_lessons_are_reporting_only_and_do_not_resurrect_retired_rows():
    import learning_store
    learning_store.init_db()
    assessment=dict(strategy='swing:market',regime='uptrend',instrument='option',
                    stats=dict(n=30,net_mean=.1,ci95=[.01,.19]),action='eligible_for_paper',drift=False)
    service.publish_assessments([assessment])
    rows=learning_store.list_lessons(learning_store.ACTIVE,'trading')
    assert len(rows)==1 and rows[0]['source']=='trading_analysis'
    assert not learning_store.list_lessons(learning_store.ACTIVE,'brain') and not learning_store.list_lessons(learning_store.ACTIVE,'runs')
    learning_store.set_lesson_status(rows[0]['id'],learning_store.RETIRED)
    service.publish_assessments([assessment])
    assert learning_store.get_lesson(rows[0]['id'])['status']==learning_store.RETIRED
    assert len(learning_store.list_lessons(scope='trading'))==1



def test_quote_outage_preserves_timed_exit_intent_without_inventing_a_fill():
    cover();identity=plan(max_hold_seconds=10)
    opening=paper.submit(identity,1,True,NOW)
    paper.process(opening,{CALL:quote(now=NOW+2)},NOW+2,True)
    class Offline:
        def quotes(self,symbols):raise options.OptionsDataError('offline')
    result=service.monitor_paper(Offline(),NOW+20,True,clock=lambda:NOW+20)
    assert 'quote_provider_unavailable' in result['issues']
    with closing(market._connect()) as conn:
        exit_order=conn.execute("SELECT * FROM paper_orders WHERE plan=? AND purpose='close'",(identity,)).fetchone()
    assert exit_order and exit_order['status']=='accepted' and exit_order['filled']==0
    assert not store.outcomes()


def test_overdue_missing_outcomes_prevent_survivor_only_strategy_promotion():
    cover();identity=plan(max_hold_seconds=10)
    order=paper.submit(identity,1,True,NOW)
    paper.process(order,{CALL:quote(now=NOW+2)},NOW+2,True)
    result=selection.assess('swing:market','uptrend','option',NOW+20)
    assert result['overdue_outcomes']==1
    assert 'overdue_paper_outcomes' in result['reasons']



def test_direction_is_part_of_registered_learning_context(monkeypatch):
    monkeypatch.setattr(service,'calendar_deadline',lambda now,hold:now+86400)
    original=dict(style='swing',direction='long',hold=10,
        best=dict(kind='market',entry=100,stop=95,targets=[110,115]))
    bullish=service.record_plan('SPY',original,'uptrend',now=NOW)
    put='SPY261218P00100000'
    option=dict(symbol=put,ask=2,legs=[dict(symbol=put,side='buy')],
                scenarios={},quote_quality={},lifecycle={})
    bearish=service.record_plan('SPY',dict(original,direction='short'),'uptrend',option,now=NOW+1)
    assert store.plan(bullish[0])['strategy']=='swing:market:long'
    assert store.plan(bearish[0])['strategy']=='swing:market:short'
    assert store.plan(bearish[0])['instrument']=='option'


def test_debit_vertical_cannot_be_registered_above_payoff_width():
    with pytest.raises(ValueError,match='strike width'):
        plan(instrument='debit_spread',limit_price=6,risk_per_unit=600)



def test_unknown_buying_power_prevents_complete_portfolio_claim():
    account=dict(broker='tradier',account='A',status='ok',equity=10000,cash=10000,positions=[])
    result=risk.analyze(dict(updated=NOW,accounts=[account]),now=NOW)
    assert result['groups']['live']['buying_power_unknown']==1
    assert not result['groups']['live']['complete'] and not result['complete']
    assert 'unknown_buying_power' in result['groups']['live']['issues']
