"""The family reference examples and the measured cost paths must agree."""
from decimal import Decimal
import json
from pathlib import Path
from unittest import TestCase

from vouch.estimate import estimate
from vouch.schedule_review import amount


class MeasuredPrices(TestCase):
    def bill(self, qty, rate):
        totals = {'slab_m3':qty}
        model = dict(totals=totals, elements=[dict(id='floor', quantities=totals, sources=['A101'])])
        rates = {} if rate is None else {'slab_m3':dict(unit='m3', material=rate)}
        return estimate(model, dict(currency='NZD', basis='Test', rates=rates))

    def test_rounding_at_the_boundary(self):
        for qty, rate, expected in [(0.5, 2.01, 1.01), (0.3349999995, 1, 0.34),
                                    (0.33499999, 1, 0.33), (10000000.004999995, 1, 10000000.01)]:
            with self.subTest(qty=qty):
                self.assertEqual(self.bill(qty, rate)['total'], expected)
                self.assertEqual(amount(qty, rate), expected)

    def test_missing_measurement_blank_rate_and_free_work(self):
        for qty, rate in [(0, 42), (3, None)]:
            bill = self.bill(qty, rate)
            self.assertIsNone(bill['total'])
            self.assertIsNone(bill['priced_subtotal'])
            self.assertIsNone(bill['rows'][0]['cost'])
            self.assertIsNone(amount(qty, rate))
        self.assertEqual(self.bill(0, 42)['missing'], ['slab_m3'])
        self.assertEqual(self.bill(0, 42)['unpriced'], [])
        self.assertEqual(self.bill(3, None)['unpriced'], ['slab_m3'])
        self.assertEqual(self.bill(3, 0)['total'], 0)
        self.assertEqual(amount(3, 0), 0)

    def test_fractional_waste_and_plant_keep_full_precision_until_the_line(self):
        rate = dict(unit='m3', material=0.1, waste=0.05, labour_h=0.1, labour_rate=0.25,
                    plant_h=0.1, plant_rate=0.05)
        qty = {'slab_m3':10}
        model = dict(totals=qty, elements=[dict(id='floor', quantities=qty, sources=['A101'])])
        bill = estimate(model, dict(currency='NZD', basis='Test', rates={'slab_m3':rate}))
        self.assertEqual(bill['rows'][0]['rate'], 0.135)
        self.assertEqual(bill['rows'][0]['order_quantity'], 10.5)
        self.assertEqual(bill['total'], 1.35)

    def test_office_rounds_before_splitting_the_line(self):
        from vouch.building_costs import _price
        parts = [dict(id=k, quantity=0.0005, sources=['A101']) for k in ('B','A')]
        rows = [dict(code='floor', quantity=0.001, parts=parts)]
        job = dict(seq=0, author='Reviewer', source='Test', model='example',
                   rates={'floor':334.999999}, checksum=None)
        result = _price(dict(model_hash='example'), rows, job)
        self.assertEqual(result['subtotal'], 0.34)
        self.assertEqual([part['amount'] for part in parts], [0.17, 0.17])

    def test_rate_cents_stay_with_their_own_activities(self):
        from vouch.civil_options import _price
        rows = [dict(rate_id=key, trade='Work', unrounded_cost='0.335') for key in 'ABC']
        self.assertEqual(_price(rows)['total_cents'], 102)
        self.assertEqual([r['cost_cents'] for r in rows], [34, 34, 34])
        # Split one rate over activities without charging for three rounded lines.
        for row in rows:
            row['rate_id'] = 'A'
        self.assertEqual(_price(rows)['total_cents'], 101)
        self.assertEqual([r['cost_cents'] for r in rows], [34, 34, 33])


class FamilyPrices(TestCase):
    def test_shared_examples(self):
        from vouch import price_check as price
        book = json.loads(Path(price.__file__).with_name('price-cases.json').read_text(),
                          parse_float=Decimal)
        self.assertEqual(book['version'], 1)
        for item in book['round']:
            with self.subTest(rounding=item):
                self.assertEqual(price.round_to(Decimal(item['n']), Decimal(item.get('step', '0.01'))),
                                 item['is'])
        for case in book['cases']:
            with self.subTest(estimate=case['name']):
                report = price.totals(case['estimate'], case['rates'], case.get('picks', ()))
                self.assertEqual({k:report[k] for k in case['expect']}, case['expect'])
                rows = {row['id']:row['sell'] for row in report['rows']}
                for key, expected in case.get('rows', {}).items():
                    self.assertEqual(rows[key], expected)
