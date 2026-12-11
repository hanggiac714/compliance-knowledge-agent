"""Dated explicit prices; absent usage/rates never become a zero-cost claim."""
from datetime import date,datetime,timezone
from decimal import Decimal,InvalidOperation
import hashlib
import json
import os
from pathlib import Path
from .settings import ROOT


def calculate(usages,attempts):
    unknown=dict(status='unknown_not_priced',amount=None,currency=None)
    path=Path(os.getenv('COMPLIANCE_MODEL_PRICE_FILE',str(ROOT/'data/runtime/model-prices.local.json')))
    if not path.is_file():return unknown|{'reason':'price_file_missing'}
    try:
        raw=path.read_bytes();book=json.loads(raw);rows=book['prices']
        if book.get('schema_version')!=1 or not isinstance(rows,list):raise ValueError()
        if not usages or sum(a.get('wire_started',True) for a in attempts)>len(usages):
            return unknown|{'reason':'usage_missing_for_attempts'}
        total=Decimal(0);currencies=set();applied=[]
        for usage in usages:
            if not usage.get('config_id') or any(type(usage.get(k)) is not int or usage[k]<0 for k in ['prompt_tokens','completion_tokens']):
                return unknown|{'reason':'usage_incomplete'}
            day=date.fromisoformat(usage['observed_date'])
            matches=[row for row in rows if row['config_id']==usage['config_id'] and date.fromisoformat(row['effective_from'])<=day]
            if not matches:return unknown|{'reason':'config_price_missing'}
            matches.sort(key=lambda row:row['effective_from']);row=matches[-1]
            if sum(other['effective_from']==row['effective_from'] for other in matches)>1:raise ValueError()
            currency=row['currency']
            if currency not in {'CNY','USD'}:raise ValueError()
            input_rate=Decimal(str(row['input_per_million']));output_rate=Decimal(str(row['output_per_million']))
            if not all(rate.is_finite() and Decimal(0)<=rate<=Decimal('1000000') for rate in [input_rate,output_rate]):raise ValueError()
            total+=(input_rate*usage['prompt_tokens']+output_rate*usage['completion_tokens'])/Decimal(1000000)
            currencies.add(currency);applied.append(row['effective_from'])
        if len(currencies)!=1:return unknown|{'reason':'mixed_currency_no_conversion'}
        return dict(status='calculated_from_reported_usage',amount=str(total.quantize(Decimal('.00000001'))),
                    currency=next(iter(currencies)),price_book_sha256=hashlib.sha256(raw).hexdigest(),effective_dates=sorted(set(applied)))
    except (KeyError,ValueError,TypeError,OSError,InvalidOperation):return unknown|{'reason':'price_configuration_invalid'}
