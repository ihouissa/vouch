"""Revision-specific NZD unit rate libraries with an editable CSV exchange."""
import csv
from hashlib import sha256
from io import StringIO
import re

from .estimate import BILL, amount
from .intake import Review

FIELDS = ('metric','unit','material','waste','labour_h','labour_rate','plant_h','plant_rate')


def rate_csv(config):
    output = StringIO()
    writer = csv.DictWriter(output,fieldnames=FIELDS)
    writer.writeheader()
    for metric in BILL:
        values = {k:(f'{v:.9f}'.rstrip('0').rstrip('.') if type(v)==float else v)
                  for k,v in config['rates'][metric].items()}
        writer.writerow(dict(metric=metric,**values))
    return output.getvalue()


def read_rates(arg):
    if not isinstance(arg,dict) or set(arg)!={'basis','csv'}:
        raise Review('Supply a rate source and a complete CSV')
    source, raw = arg['basis'], arg['csv']
    if not isinstance(source,str) or not source.strip() or not source.isprintable() or len(source)>150:
        raise Review('Enter a source label up to 150 characters')
    if not isinstance(raw,str) or not 0<len(raw)<=16000:
        raise Review('Use the rate template up to 16,000 characters')
    try:
        reader = csv.reader(StringIO(raw.lstrip('\ufeff')),strict=True)
        if tuple(next(reader,[]))!=FIELDS:
            raise Review('Keep all eight template headers in order')
        rates = {}
        for line,row in enumerate(reader,2):
            if not row:
                continue
            if len(row)!=len(FIELDS):
                raise Review(f'Expected eight cells in rate row {line}')
            key,unit,*values = [v.strip() for v in row]
            if key not in BILL or key in rates:
                raise Review(f'Unknown or duplicate measure in rate row {line}')
            if unit!=key.split('_')[-1]:
                raise Review(f'Unexpected unit for {key}')
            data = dict(unit=unit)
            for field,value in zip(FIELDS[2:],values):
                if not value:
                    continue
                if not re.fullmatch(r'[0-9]{1,10}(?:\.[0-9]{1,9})?',value):
                    raise Review(f'Enter a nonnegative decimal for {key} {field}')
                data[field] = float(amount(float(value)))
            if 'material' not in data:
                raise Review(f'Supply material cost for {key}. Enter 0 only if it is free.')
            if data.get('waste',0)>1:
                raise Review('Waste must be a fraction between 0 and 1. Use 0.05 for 5%.')
            for group in ('labour','plant'):
                if (group+'_h' in data)!=(group+'_rate' in data):
                    raise Review(f'Supply both {group} hours and hourly rate for {key}')
            rates[key] = data
    except csv.Error as exc:
        raise Review('Invalid rate CSV') from exc
    if set(rates)!=set(BILL):
        raise Review('Missing rates for '+', '.join(sorted(set(BILL)-rates.keys())))
    return dict(currency='NZD',basis='User rates · '+source.strip(),rates=rates,
                rate_source_sha256=sha256(raw.encode()).hexdigest())
