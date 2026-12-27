"""The same price rules in Python, with exact decimals. It runs the shared cases: python3 price_check.py [cases file]
Written from price.md, not from price.js, so the two check each other. An app in Python can copy `line` and `totals`. MIT licence."""
import json, sys
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

num = lambda x: D(str(x))
NEAR, GROWS = D('0.000000001'), D(2) ** -50  # a number this close to a half counts as a half; above about a million the distance grows with the number


def round_to(n, step=D('0.01')):
    n += max(NEAR, abs(n) * GROWS).copy_sign(n) if n else 0
    return (n / step).quantize(D(1), rounding=ROUND_HALF_UP) * step + 0


def line(l, rates):
    get = lambda k: num(l[k]) if l.get(k) is not None else None
    rate_of = lambda k: get(k) if get(k) is not None else (num(rates[k]) if rates.get(k) is not None else None)
    qty, hours, mat, out, rate = (get(k) for k in ('qty', 'hours', 'mat', 'out', 'rate'))
    charge, wage, markup = rate_of('charge'), rate_of('wage'), rate_of('markup') or D(0)
    lack = None
    if qty is None or qty <= 0:
        lack = 'amount'
    elif rate is None and ((hours, mat, out) == (None, None, None) or (hours and charge is None)):
        lack = 'price'
    if lack:
        return dict(lack=lack, known=False, sell=D(0), cost=D(0), hours=D(0), mat=D(0), out=D(0))
    known = (rate is None or hours is not None) and not (hours and wage is None)
    h, m, o = (qty * (x or 0) for x in (hours, mat, out))
    sell = qty * rate if rate is not None else (h * charge if h else 0) + (m + o) * (1 + markup)
    cost = (h * wage if h else 0) + m + o if known else D(0)
    return dict(lack=None, known=known, sell=round_to(sell, num(l.get('step', 0.01))), cost=round_to(cost), hours=h, mat=round_to(m), out=round_to(o))


def totals(est, rates, picks=()):
    rates = {**rates, **est.get('rates', {})}
    rows = [dict(id=l['id'], **line(l, rates)) for s in est['sections'] for l in s['lines'] if not l.get('option') or l['id'] in picks]
    add = lambda k: sum((r[k] for r in rows), D(0))
    ids = lambda f: [r['id'] for r in rows if f(r)]
    together = add('sell')
    worked = round_to(together, num(est['step'])) if est.get('step') else together
    net = round_to(worked + num(est.get('adjust', 0)))
    tax = round_to(net * num(rates.get('tax') or 0))
    total, deposit = net + tax, round_to((net + tax) * num(est.get('deposit', 0)))
    missing, unpriced, unknown = ids(lambda r: r['lack'] == 'amount'), ids(lambda r: r['lack'] == 'price'), ids(lambda r: not r['lack'] and not r['known'])
    cost, mat, out, hours, sure = add('cost'), add('mat'), add('out'), add('hours'), not unknown
    return dict(rows=rows, count=len(rows), missing=missing, unpriced=unpriced, unknown=unknown, complete=bool(rows) and not missing and not unpriced,
                together=together, worked=worked, net=net, tax=tax, total=total, deposit=deposit, rest=total - deposit, hours=hours, cost=cost, mat=mat, out=out,
                wages=cost - mat - out if sure else None, profit=net - cost if sure else None, perHour=round_to((net - mat - out) / hours) if sure and hours else None)


if __name__ == '__main__':
    book = json.loads(Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name('price-cases.json')).read_text())
    bad = 0
    def same(name, got, want):
        global bad
        ok = got == num(want) if isinstance(want, (int, float)) and not isinstance(want, bool) else got == want
        if not ok:
            bad += 1
            print(f'FAIL {name}: {got}, not {want}')
    for r in book['round']:
        same(f"round {r['n']}", round_to(num(r['n']), num(r.get('step', 0.01))), r['is'])
    for c in book['cases']:
        t = totals(c['estimate'], c['rates'], c.get('picks', ()))
        for k, want in c['expect'].items():
            same(f"{c['name']}, {k}", t[k], want)
        for i, want in c.get('rows', {}).items():
            same(f"{c['name']}, line {i}", next(r['sell'] for r in t['rows'] if r['id'] == i), want)
    print(f"{len(book['round'])} roundings and {len(book['cases'])} cases, {bad} wrong")
    sys.exit(bool(bad))
