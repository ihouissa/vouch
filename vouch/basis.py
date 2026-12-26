"""Resolve price and programme assumptions for one saved revision."""
from .estimate import BILL


def basis(state, default):
    if state and state.get('programme'):
        default = {**default, 'programme':state['programme']}
    if not state or not state.get('price_book'):
        return default
    config = {**default, **state['price_book']}
    matches = sum(row == default.get('rates',{}).get(key) for key,row in config['rates'].items())
    if matches:
        config['basis'] += f' · {matches} of {len(BILL)} rates match the sample'
    return config
