"""Read-only verification of exact deliverables, multiplier and exercise style.

Uses Alpaca's documented show_deliverables=true contract list. Missing fields,
adjusted roots, cash/mixed/delayed deliverables and unavailable credentials fail
closed. No premium multiplier is inferred from the OCC identifier or share size.
"""
from __future__ import annotations
import time
from collections import defaultdict
import httpx
import market
from trading_quality import contract,number

URL='https://paper-api.alpaca.markets/v2/options/contracts'


def parse_metadata(row):
    parsed=contract(row['symbol'])
    if row.get('root_symbol')!=parsed['underlying'] or row.get('underlying_symbol')!=parsed['underlying']:
        raise ValueError('adjusted root/underlying not supported')
    if row.get('expiration_date')!=parsed['expiration'] or row.get('type')!=parsed['type'] or number(row.get('strike_price'))!=parsed['strike']:
        raise ValueError('contract identity mismatch')
    deliverables=row.get('deliverables')
    if not isinstance(deliverables,list) or len(deliverables)!=1: raise ValueError('one standard equity deliverable required')
    delivery=deliverables[0]
    if (delivery.get('type')!='equity' or delivery.get('symbol')!=parsed['underlying']
        or number(delivery.get('amount'))!=100 or delivery.get('delayed_settlement') is not False):
        raise ValueError('nonstandard or unknown deliverable')
    if number(row.get('multiplier'))!=100 or number(row.get('size'))!=100:
        raise ValueError('unsupported or unknown premium multiplier')
    if row.get('style') not in ('american','european'): raise ValueError('unknown exercise style')
    return dict(multiplier=100,multiplier_verified=True,deliverable_verified=True,
                exercise_style=row['style'],settlement='physical',metadata_source=URL,
                metadata_checked_at=time.time(),tradable=row.get('tradable') is True,
                deliverables=deliverables)


def enrich(quotes,client=None,credentials=None):
    groups=defaultdict(list)
    for symbol in quotes:
        try:
            parsed=contract(symbol)
            groups[(parsed['underlying'],parsed['expiration'])].append(symbol)
        except ValueError: pass
    if not groups: return {'verified':0,'missing':[]}
    key,secret=credentials if credentials is not None else market.keys()
    if not key or not secret: return {'verified':0,'missing':sorted(symbol for values in groups.values() for symbol in values)}
    own=client is None;client=client or httpx.Client(timeout=5);verified=set();started=time.monotonic();requests=0
    try:
        for (root,expiry),symbols in list(groups.items())[:20]:
            strikes=[contract(symbol)['strike'] for symbol in symbols]
            params={'underlying_symbols':root,'expiration_date':expiry,'strike_price_gte':min(strikes),
                    'strike_price_lte':max(strikes),'show_deliverables':'true','limit':1000}
            try:
                for _ in range(10):
                    if requests>=25 or time.monotonic()-started>15:break
                    requests+=1
                    response=client.get(URL,params=params,headers={'APCA-API-KEY-ID':key,'APCA-API-SECRET-KEY':secret})
                    response.raise_for_status();body=response.json()
                    for row in body.get('option_contracts') or []:
                        symbol=row.get('symbol')
                        if symbol not in symbols:continue
                        try:metadata=parse_metadata(row)
                        except (ValueError,KeyError,TypeError):continue
                        quotes[symbol].update(metadata);verified.add(symbol)
                    token=body.get('next_page_token')
                    if not token:break
                    params['page_token']=token
            except (httpx.HTTPError,ValueError,TypeError,AttributeError):
                pass
    finally:
        if own:client.close()
    return {'verified':len(verified),'missing':sorted(symbol for values in groups.values() for symbol in values if symbol not in verified)}
