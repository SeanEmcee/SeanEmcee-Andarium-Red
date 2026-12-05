"""Sixth-attempt resource-separated admission, receipt and hard-time policy.

No provider writes or authorization. Historical USD25 remains reserved;
compute credits never reduce the compute meter. Independently enforce zero
billed charges and full ancillary allowance offsets. The active production
ancestry/owner gate remains mandatory and is not granted by this module.
"""
from decimal import Decimal, InvalidOperation
from collections.abc import Mapping
import hashlib
import json
import re
from types import SimpleNamespace
from modal_qualification_admission import rates_per_second

D=Decimal
MONTHLY=D('30')
PRIOR=D('25')
ATTEMPT=D('2')
MAX_PROVIDER_SECONDS=1200
MIN_PROVIDER_SECONDS=1020
PUBLISH_SECONDS=180
COMMIT_SECONDS=60
INDEPENDENT_SECONDS=180
CREATE_MARGIN=30
MIN_CONTROLLER_SECONDS=MIN_PROVIDER_SECONDS+INDEPENDENT_SECONDS+CREATE_MARGIN
HISTORICAL_GROSS_FLOOR=D('2.83932453')
HISTORICAL_COMPUTE_FLOOR=D('1.17')
HISTORICAL_DISCREPANCY=D('0.02')
RESOURCE_KEYS={'Deployed Apps','LLM Tokens','Network Egress','Volumes'}
ADJUSTMENT_KEYS={'Credits','Free Storage','Network Egress Allowance','Plan Cost','Reservation Adjustment'}
RATE_KEYS={'cpu_hour_cost_sandbox','mem_gib_hour_cost_sandbox','egress_gib_cost','volume_storage_gib_month_cost'}


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()+b'\n'


def decimal(value):
    if type(value) is not D or not value.is_finite():
        raise ValueError('nonfinite or nondecimal billing evidence')
    return value


def number(value):
    if not isinstance(value,str) or not 0<len(value)<=80:
        raise ValueError('invalid sealed monetary value')
    try: n=D(value)
    except InvalidOperation: raise ValueError('invalid sealed monetary value') from None
    if not n.is_finite() or str(n)!=value:
        raise ValueError('noncanonical sealed monetary value')
    return n


def rate_snapshot(rates):
    # Modal's SDK returns a Mapping, not necessarily a dict. Read the
    # exact required keys directly; SDK iteration can omit deprecated keys.
    # Missing/blocked keys and non-Decimal values remain fail-closed.
    if not isinstance(rates,Mapping):
        raise ValueError('authenticated rates must be a mapping')
    result={}
    for key in sorted(RATE_KEYS):
        value=rates.get(key)
        if value is None:
            raise ValueError('authenticated rate missing: '+key)
        result[key]=decimal(value)
    if any(v<=0 for v in result.values()):
        raise ValueError('nonpositive authenticated rate')
    return result


def compute_reserve(rates):
    rates=rate_snapshot(rates)
    cpu,ram=rates_per_second(rates)
    reserve=MAX_PROVIDER_SECONDS*(8*cpu+64*ram)
    if not 0<reserve<=ATTEMPT/2:
        raise ValueError('1200-second compute reservation exceeds half of allowance')
    return reserve


def observation(summary):
    resources=summary.metered_cost_breakdown
    adjustments=summary.adjustments
    if type(resources) is not dict or set(resources)!=RESOURCE_KEYS or type(adjustments) is not dict or set(adjustments)!=ADJUSTMENT_KEYS:
        raise ValueError('unreviewed billing categories')
    gross=decimal(summary.metered_cost);billed=decimal(summary.billed_cost)
    r={k:decimal(v) for k,v in resources.items()}
    a={k:decimal(v) for k,v in adjustments.items()}
    if gross<0 or billed!=0 or any(v<0 for v in r.values()):
        raise ValueError('paid or negative billing evidence')
    residual=gross-sum(r.values(),D(0))
    if abs(residual)>D('0.01'):
        raise ValueError('gross resource breakdown does not reconcile')
    if (r['LLM Tokens']!=0 or r['Network Egress']!=0 or
        a['Free Storage']!=-r['Volumes'] or a['Network Egress Allowance']!=0 or
        a['Plan Cost']!=0 or a['Reservation Adjustment']!=0 or a['Credits']>0):
        raise ValueError('ancillary charge is not fully and independently covered')
    compute=max(HISTORICAL_COMPUTE_FLOOR,r['Deployed Apps'],-a['Credits'],gross-r['Volumes'])
    # Retain the qualified discrepancy even if gross subsequently increases.
    uncertainty=max(HISTORICAL_DISCREPANCY,HISTORICAL_GROSS_FLOOR-gross)
    return {'gross':str(gross),'billed':str(billed),
            'resources':{k:str(v) for k,v in r.items()},
            'adjustments':{k:str(v) for k,v in a.items()},
            'compute_upper':str(compute),'uncertainty':str(uncertainty)}


def validate_observation(obs):
    if not isinstance(obs,dict) or set(obs)!={'gross','billed','resources','adjustments','compute_upper','uncertainty'}:
        raise ValueError('sealed observation schema differs')
    if not isinstance(obs['resources'],dict) or not isinstance(obs['adjustments'],dict):
        raise ValueError('sealed resource maps differ')
    summary=SimpleNamespace(metered_cost=number(obs['gross']),billed_cost=number(obs['billed']),
        metered_cost_breakdown={k:number(v) for k,v in obs['resources'].items()},
        adjustments={k:number(v) for k,v in obs['adjustments'].items()})
    if observation(summary)!=obs:
        raise ValueError('sealed observation arithmetic differs')
    return obs


def enforce(initial,current,reserve,*,prospective):
    validate_observation(initial);validate_observation(current)
    start=number(initial['compute_upper']);meter=number(current['compute_upper'])
    gross=number(current['gross'])
    uncertainty=max(number(initial['uncertainty']),number(current['uncertainty']))
    if (number(current['gross'])<number(initial['gross']) or meter<start or
        number(current['resources']['Deployed Apps'])<number(initial['resources']['Deployed Apps'])):
        raise ValueError('meter decreased during authorization')
    if meter-start+reserve>ATTEMPT:
        raise ValueError('attempt compute delta plus reserve exceeds USD2')
    # At admission also reserve the entire possible future meter increase.
    # At each later check keep the full pending-compute reservation intact.
    exposure=meter+uncertainty+PRIOR+ATTEMPT+reserve*(2 if prospective else 1)
    if exposure>MONTHLY or max(gross,HISTORICAL_GROSS_FLOOR)+ATTEMPT>MONTHLY:
        raise ValueError('conservative compute or actual gross usage ceiling exceeded')
    return exposure


def make_proof(summary,rates,window_sha):
    if not isinstance(window_sha,str) or not re.fullmatch(r'[0-9a-f]{64}',window_sha):
        raise ValueError('exact immutable dashboard window required')
    initial=observation(summary); rates=rate_snapshot(rates)
    reserve=compute_reserve(rates)
    enforce(initial,initial,reserve,prospective=True)
    body={'schema':1,'window_sha256':window_sha,'initial':initial,
          'rates':{k:str(v) for k,v in rates.items()},'compute_reserve_usd':str(reserve),
          'monthly_usd':'30','prior_reserve_usd':'25','attempt_usd':'2',
          'provider_timeout_cap_seconds':MAX_PROVIDER_SECONDS}
    return body|{'sha256':hashlib.sha256(canonical(body)).hexdigest()}


def validate_proof(proof,window_sha=None):
    fixed={'schema':1,'monthly_usd':'30','prior_reserve_usd':'25','attempt_usd':'2',
           'provider_timeout_cap_seconds':MAX_PROVIDER_SECONDS}
    if not isinstance(proof,dict) or set(proof)!=set(fixed)|{'window_sha256','initial','rates','compute_reserve_usd','sha256'}:
        raise ValueError('exact credit receipt required')
    if any(type(proof[k]) is not type(v) or proof[k]!=v for k,v in fixed.items()):
        raise ValueError('credit reservation contract differs')
    if not isinstance(proof['window_sha256'],str) or not re.fullmatch(r'[0-9a-f]{64}',proof['window_sha256']) or (window_sha is not None and proof['window_sha256']!=window_sha):
        raise ValueError('credit receipt dashboard binding differs')
    if proof['sha256']!=hashlib.sha256(canonical({k:v for k,v in proof.items() if k!='sha256'})).hexdigest():
        raise ValueError('credit receipt seal differs')
    if not isinstance(proof['rates'],dict) or set(proof['rates'])!=RATE_KEYS:
        raise ValueError('sealed rates differ')
    reserve=compute_reserve({k:number(v) for k,v in proof['rates'].items()})
    if number(proof['compute_reserve_usd'])!=reserve:
        raise ValueError('credit receipt reserve differs')
    initial=validate_observation(proof['initial'])
    enforce(initial,initial,reserve,prospective=True)
    return reserve


def recheck(proof,summary,rates,window_sha,*,prospective=False):
    reserve=validate_proof(proof,window_sha)
    if {k:str(v) for k,v in rate_snapshot(rates).items()}!=proof['rates']:
        raise ValueError('authenticated rates drifted')
    current=observation(summary)
    enforce(proof['initial'],current,reserve,prospective=prospective)
    return current


def provider_seconds(remaining_controller):
    # Whole independent readback and create margin survive the VM cap.
    seconds=min(MAX_PROVIDER_SECONDS,int(remaining_controller)-INDEPENDENT_SECONDS-CREATE_MARGIN)
    if not MIN_PROVIDER_SECONDS<=seconds<=MAX_PROVIDER_SECONDS:
        raise ValueError('insufficient provider phase window')
    return seconds
