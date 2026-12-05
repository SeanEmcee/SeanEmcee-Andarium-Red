"""Credential-free tests for the source-owned free-credit contract."""
from decimal import Decimal as D
from types import SimpleNamespace as NS
from datetime import datetime,timedelta,timezone
from time import monotonic
import copy
import hashlib
import json
from unittest.mock import Mock
from collections.abc import Mapping
from types import MappingProxyType

import modal_compact_credit_budget as budget
from modal_dependency_ingress import encode

RATES={'cpu_hour_cost_sandbox':D('0.141912'),'mem_gib_hour_cost_sandbox':D('0.024012'),
       'egress_gib_cost':D('0.04'),'volume_storage_gib_month_cost':D('0.09')}
RATE=D('0.89068800')
GROSS=D('2.81932453')

def summary(delta=D(0)):
    return NS(metered_cost=GROSS+delta,billed_cost=D(0),
        metered_cost_breakdown={'Deployed Apps':D('1.16928529')+delta,'LLM Tokens':D(0),
            'Network Egress':D(0),'Volumes':D('1.64932453')},
        adjustments={'Credits':-D('1.17')-delta,'Free Storage':D('-1.64932453'),
            'Network Egress Allowance':D(0),'Plan Cost':D(0),'Reservation Adjustment':D(0)})

def proof(window):
    return budget.make_proof(summary(),RATES,window['sha256'])

def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('unsafe free-credit transaction accepted')

def mapping_contract():
    class RateMapping(Mapping):
        def __init__(self,values):self.values=values
        def __getitem__(self,key):return self.values[key]
        def __iter__(self):return iter(k for k in self.values if k!='egress_gib_cost')
        def __len__(self):return len(self.values)-1
    for rates in (MappingProxyType(RATES),RateMapping(RATES)):
        assert not isinstance(rates,dict)
        assert budget.rate_snapshot(rates)==RATES
        assert budget.compute_reserve(rates)==RATE
        receipt=budget.make_proof(summary(),rates,'a'*64)
        assert budget.recheck(receipt,summary(),rates,'a'*64,prospective=True)==receipt['initial']
    for bad in ([],NS(get=RATES.get),RateMapping({k:v for k,v in RATES.items() if k!='egress_gib_cost'}),
                RateMapping(RATES|{'egress_gib_cost':D('NaN')}),
                RateMapping(RATES|{'egress_gib_cost':0.04}),
                RateMapping(RATES|{'volume_storage_gib_month_cost':D('0')})):
        reject(lambda bad=bad:budget.rate_snapshot(bad))
    print('MAPPING_RATE_CONTRACT_AND_FAIL_CLOSED_KEYS_PASS',flush=True)


def pinned_sdk_contract():
    import importlib.metadata
    import inspect
    from modal._workspace import _WorkspaceBillingRates,_WorkspaceBillingManager
    assert importlib.metadata.version('modal')=='1.6.4'
    assert issubclass(_WorkspaceBillingRates,Mapping) and not issubclass(_WorkspaceBillingRates,dict)
    source=inspect.getsource(_WorkspaceBillingManager.rates)
    assert '_WorkspaceBillingRates(' in source
    # Construct the SDK's own response class from synthetic numeric strings,
    # without hydrating a Workspace or calling any remote service.
    fixture=_WorkspaceBillingRates({k:str(v) for k,v in RATES.items()},{},{},'fixture')
    assert budget.rate_snapshot(fixture)==RATES and budget.compute_reserve(fixture)==RATE
    assert budget.validate_proof(budget.make_proof(summary(),fixture,'a'*64))==RATE
    blocked=_WorkspaceBillingRates({k:str(v) for k,v in RATES.items()},{},
                                   {'egress_gib_cost':'fixture unavailable'},'fixture')
    reject(lambda:budget.rate_snapshot(blocked))
    print('PINNED_MODAL_1_6_4_ACTUAL_RATE_MAPPING_CONTRACT_PASS; NO_PROVIDER_ACCESS',flush=True)


def main():
    mapping_contract()
    initial=summary();pin='a'*64
    receipt=budget.make_proof(initial,RATES,pin)
    assert budget.validate_proof(receipt,pin)==RATE
    assert budget.enforce(receipt['initial'],receipt['initial'],RATE,prospective=True)==D('29.97137600')
    after=budget.recheck(receipt,summary(RATE),RATES,pin)
    assert budget.enforce(receipt['initial'],after,RATE,prospective=False)==D('29.97137600')
    assert D(after['uncertainty'])==D('.02')
    reject(lambda:budget.make_proof(summary(D('.02862401')),RATES,pin))
    reject(lambda:budget.recheck(receipt,summary(D('.91931201')),RATES,pin))
    reject(lambda:budget.recheck(receipt,summary(D('-.01')),RATES,pin))
    reject(lambda:budget.recheck(receipt,initial,RATES|{'cpu_hour_cost_sandbox':D('.141913')},pin))
    reject(lambda:budget.recheck(receipt,initial,RATES,'b'*64))
    for field,value in [('billed_cost',D('.01')),('metered_cost',D('NaN')),
        ('metered_cost_breakdown',initial.metered_cost_breakdown|{'Unknown':D(0)}),
        ('metered_cost_breakdown',initial.metered_cost_breakdown|{'Network Egress':D('.01')}),
        ('adjustments',initial.adjustments|{'Free Storage':D('-1')}),
        ('adjustments',initial.adjustments|{'Credits':D('1')}),
        ('adjustments',initial.adjustments|{'Plan Cost':D('.01')})]:
        altered=NS(**(vars(initial)|{field:value}))
        reject(lambda:budget.recheck(receipt,altered,RATES,pin))
    for key,value in [('prior_reserve_usd','24'),('monthly_usd','42.50'),('attempt_usd','3'),
                      ('provider_timeout_cap_seconds',1201),('compute_reserve_usd','0.5')]:
        altered=receipt|{key:value}
        altered['sha256']=hashlib.sha256(budget.canonical({k:v for k,v in altered.items() if k!='sha256'})).hexdigest()
        reject(lambda:budget.validate_proof(altered,pin))
    mutated=copy.deepcopy(receipt);mutated['initial']['compute_upper']='0'
    reject(lambda:budget.validate_proof(mutated,pin))
    assert budget.provider_seconds(1800)==1200
    assert budget.provider_seconds(1410)==1200
    assert budget.provider_seconds(1230)==1020
    reject(lambda:budget.provider_seconds(1229.999))
    print('SOURCE_CREDIT_RESERVATION_SEAL_AND_WORST_CASE_BOUNDARY_PASS',flush=True)
    # Real owning provider's checks (inert billing handle); no provider SDK.
    import modal_compact_provider as provider
    from modal_compact_completion import make_window,attempt_receipt,check_sixth_dashboard
    from modal_compact_topology import CompactCapacity,GIB
    now=datetime.now(timezone.utc);plan=CompactCapacity(224*1024**2,146*GIB,0,0,0)
    dash={'workspace':'seanemcee','observed_utc':now.isoformat(),
          'storage_upper_bytes':plan.storage_used,'egress_upper_bytes':0,
          'storage_allowance_bytes':1024*GIB,'egress_allowance_bytes':1024*GIB,
          'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}
    window=make_window(dash,now,now+timedelta(seconds=1600))
    tx=provider.CompactTransaction.__new__(provider.CompactTransaction)
    tx.state='reviewed';tx.plan=plan;tx.evidence=window;tx._window_bytes=encode(window)
    tx.deadline=monotonic()+1500;tx.credit_budget=proof(window);tx._credit_budget_bytes=encode(tx.credit_budget)
    tx.estimate=RATE;tx.initial=GROSS
    meter=Mock(return_value=summary())
    tx.workspace=NS(billing=NS(summary=meter,rates=Mock(return_value=RATES)))
    tx.check_spending()
    meter.return_value=summary(D('.03'));reject(tx.check_spending)
    tx.state='bound';meter.return_value=summary(RATE);tx.check_spending()
    meter.return_value=summary(D('.92'));reject(tx.check_spending)
    meter.return_value=summary();tx.credit_budget['prior_reserve_usd']='24';reject(tx.check_spending)
    tx.credit_budget=proof(window)
    raw=attempt_receipt('d'*40,provider.GEN,8*GIB,plan,1600,RATE,credit_budget=tx.credit_budget)
    body=json.loads(raw)
    assert body['max_credit_usd']=='2' and body['provider_timeout_cap_seconds']==1200 and body['credit_budget']==tx.credit_budget
    reject(lambda:attempt_receipt('d'*40,provider.GEN,8*GIB,plan,1200,RATE,credit_budget=tx.credit_budget))
    reject(lambda:attempt_receipt('d'*40,provider.GEN,8*GIB,plan,1600,RATE))
    reject(lambda:check_sixth_dashboard(dash|{'monthly_limit_usd':42.5,'included_compute_usd':42.5}))
    reject(lambda:check_sixth_dashboard(dash|{'out_of_pocket_limit_usd':1}))
    old=attempt_receipt('d'*40,provider.FIFTH_GEN,8*GIB,plan,1600,D('1.33603200'))
    assert json.loads(old)['max_credit_usd']=='3' and 'credit_budget' not in json.loads(old)
    print('SOURCE_PROVIDER_RECHECK_AND_IMMUTABLE_RECEIPT_CONTRACT_PASS; NO_PROVIDER_ACCESS',flush=True)

if __name__=='__main__':main()
