"""S02: real Odoo consumers, synthetic NoSDK transport, no remote accounts."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
from odoo.tests import TransactionCase, tagged
from ..models.meli_util import MeliApiNoSDK
from ..models.shipment_contract import ShipmentContractError


def fixture(name):
    return json.loads((Path(__file__).parent / 'fixtures' / 'acode' / (name + '.json')).read_text())


@tagged('post_install', '-at_install', 'acode_s02')
class TestAcodeShipmentS02(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.company.mercadolibre_seller_id = '900000002'
        self.company.mercadolibre_pricelist = self.env['product.pricelist'].create({'name': 'ACode test'})
        self.partner = self.env['res.partner'].create({
            'name': 'Synthetic Buyer', 'meli_buyer_id': '900000003', 'company_id': self.company.id})
        self.buyer = self.env['mercadolibre.buyers'].create({'name': 'Synthetic Buyer', 'buyer_id': '900000003'})
        self.product = self.env['product.product'].create({'name': 'Synthetic Item', 'list_price': 100, 'taxes_id': [(5, 0, 0)]})
        self.Model = self.env['mercadolibre.shipment']
        self.session = Mock(spec=requests.Session)
        self.client = MeliApiNoSDK(SimpleNamespace(host='https://example.invalid/proxy', get_session=lambda: self.session))
        self.client.access_token = 'SYNTHETIC-TOKEN'
        self.routes = {'': fixture('shipment'), 'orders': fixture('shipment_orders'),
                       'history': fixture('shipment_history'), 'costs': {'receiver': {'cost': 0}},
                       'sla': {'expected_date': '2026-11-27T12:00:00-03:00'}}
        self.routes['']['lead_time'].update(cost=0, list_cost=0)
        self.calls = []
        self._items()
        self.session.get.side_effect = self._get
        # Block direct MP and any accidental real requests even outside the runner.
        self.enterContext(patch.object(requests.Session, 'request', side_effect=AssertionError('network forbidden')))
        if getattr(self, '_mock_shipping_business', True):
            self.business = self.enterContext(patch.object(type(self.Model), '_update_sale_order_shipping_info'))

    def _items(self):
        grouped = {}
        for r in self.routes['orders']:
            k = (r['item_id'], r['variation_id'])
            row = grouped.setdefault(k, dict(item_id=k[0], variation_id=k[1], quantity=0,
                                             description='Synthetic Item', sender_id=900000002))
            row['quantity'] += r['requested_quantity']
        self.routes['items'] = list(grouped.values())

    def _get(self, url, **kwargs):
        prefix = 'https://example.invalid/proxy/shipments/900000001'
        self.assertTrue(url.startswith(prefix), url)
        resource = url[len(prefix):].lstrip('/')
        self.assertIn(resource, self.routes)
        self.calls.append(resource)
        h = kwargs['headers']
        self.assertEqual(h['Authorization'], 'Bearer SYNTHETIC-TOKEN')
        self.assertEqual(h['x-format-new'], 'true')
        if resource == 'orders':
            self.assertEqual(h['X-New-Domain'], 'true')
        value = self.routes[resource]
        if isinstance(value, Exception):
            raise value
        status, body = value if isinstance(value, tuple) else (200, value)
        resp = requests.Response()
        resp.status_code = status
        resp._content = b'' if status == 204 else json.dumps(body).encode()
        resp.headers['Retry-After'] = '5'
        resp.url = url
        return resp

    def _orders(self):
        records = self.env['mercadolibre.orders']
        for oid in dict.fromkeys(r['order_id'] for r in self.routes['orders']):
            refs = [r for r in self.routes['orders'] if r['order_id'] == oid]
            records |= self.env['mercadolibre.orders'].create({
                'name': 'ML ' + oid, 'order_id': oid, 'shipping_id': '900000001',
                'pack_id': refs[0].get('pack_id') or False, 'company_id': self.company.id,
                'seller': "{'id': 900000002}", 'buyer': self.buyer.id,
                'status': 'paid', 'currency_id': self.company.currency_id.name,
                'pack_order': len(self.routes['orders']) > 1,
                'total_amount': 100 * sum(r['requested_quantity'] for r in refs),
                'paid_amount': 100 * sum(r['requested_quantity'] for r in refs),
                'date_created': '2026-11-25 13:00:00', 'date_closed': '2026-11-25 13:00:00',
                'order_items': [(0, 0, {'order_item_id': r['item_id'],
                                      'order_item_variation_id': r['variation_id'] or False,
                                      'product_id': self.product.id, 'quantity': r['requested_quantity'],
                                      'unit_price': '100', 'full_unit_price': 100,
                                      'order_item_title': 'Synthetic Item'}) for r in refs]})
        return records

    def _fetch(self, order, cache=None):
        return self.Model.fetch_shipment(order, meli=self.client, config=self.company, shipment_cache=cache)

    def test_headers_snapshots_cache_and_host(self):
        headers = {'X-Trace': 'synthetic'}
        cache = {}
        first = self.Model._meli_get_shipment_resource(self.client, '900000001', headers=headers, cache=cache)
        for resource in ('items', 'orders', 'costs', 'history', 'sla', 'lead_time'):
            self.routes['lead_time'] = self.routes['']['lead_time']
            self.Model._meli_get_shipment_resource(self.client, '900000001', resource)
        again = self.Model._meli_get_shipment_resource(self.client, '900000001', cache=cache)
        self.assertEqual(first.json(), again.json())
        self.assertEqual(first.json()['id'], 900000001)
        self.assertEqual(headers, {'X-Trace': 'synthetic'})
        self.assertEqual(self.calls.count(''), 1)
        self.assertEqual(first.response_headers['retry-after'], '5')

    def test_single_order_and_reimport(self):
        self.routes['orders'] = self.routes['orders'][:1]
        self.routes['orders'][0]['pack_id'] = None
        self._items()
        order = self._orders()
        cache = {}
        receiver = self.Model._meli_shipment_receiver(self.client, order.shipping_id, cache, '900000002')
        self.assertEqual(receiver['city']['name'], 'Córdoba')
        shipment = self._fetch(order, cache)
        self.assertEqual(shipment.orders, order)
        self.assertEqual(len(shipment.shipment_items), 1)
        self.assertEqual(self.calls.count(''), 1)
        again = self._fetch(order)
        self.assertEqual(again, shipment)
        self.assertEqual(len(again.shipment_items), 1)
        self.assertFalse(again.shipment_items.variation_id)
        self.assertEqual(json.loads(again.shipment_items.data)['requested_quantity'], 1)

    def test_pack_two_orders(self):
        orders = self._orders()
        shipment = self._fetch(orders[:1])
        self.assertEqual(set(shipment.orders.ids), set(orders.ids))
        self.assertEqual(len(shipment.shipment_items), 2)
        self.assertTrue(shipment.sale_order)
        self.assertEqual(len(shipment.sale_order.order_line), 2)
        again = self._fetch(orders[:1])
        self.assertEqual(again.sale_order, shipment.sale_order)
        self.assertEqual(len(again.sale_order.order_line), 2)

    def test_same_item_different_orders_quantities(self):
        self.routes['orders'][1].update(item_id=self.routes['orders'][0]['item_id'], variation_id=None)
        self._items()
        orders = self._orders()
        shipment = self._fetch(orders[:1])
        self.assertEqual(len(shipment.shipment_items), 2)
        self.assertEqual(sorted(shipment.sale_order.order_line.mapped('product_uom_qty')), [1, 2])
        self._fetch(orders[:1])
        self.assertEqual(len(shipment.sale_order.order_line), 2)
        ids = [json.loads(i.data)['sale_line_id'] for i in shipment.shipment_items]
        self.assertEqual(len(set(ids)), 2)

    def test_multiple_lines_one_order(self):
        self.routes['orders'][1]['order_id'] = self.routes['orders'][0]['order_id']
        self._items()
        order = self._orders()
        shipment = self._fetch(order)
        self.assertEqual(len(shipment.orders), 1)
        self.assertEqual(len(shipment.shipment_items), 2)
        self.assertEqual(len(shipment.sale_order.order_line), 2)

    def test_missing_order_preserves_existing(self):
        orders = self._orders()
        shipment = self._fetch(orders[:1])
        before = shipment.orders.ids
        extra = dict(self.routes['orders'][0], order_id='900000099')
        self.routes['orders'].append(extra)
        self._items()
        result = self._fetch(orders[:1])
        self.assertTrue(result['shipment_pending'])
        self.assertEqual(shipment.orders.ids, before)
        self.assertEqual(len(shipment.sale_order.order_line), 2)

    def test_orders_empty_http_errors_and_timeout(self):
        orders = self._orders()
        original = deepcopy(self.routes['orders'])
        for response in [(204, None), (200, []), (401, {}), (403, {}), (404, {}), (429, {}), (503, {}), requests.Timeout('synthetic')]:
            with self.subTest(response=str(response)):
                self.routes['orders'] = response
                result = self._fetch(orders[:1])
                self.assertTrue(result['shipment_pending'])
                self.assertFalse(self.Model.search([('shipping_id', '=', '900000001')]))
        self.routes['orders'] = original

    def test_wrong_seller_and_company(self):
        orders = self._orders()
        self.routes['orders'][1]['seller_id'] = 999999999
        self.assertTrue(self._fetch(orders[:1])['shipment_pending'])
        self.routes['orders'][1]['seller_id'] = 900000002
        orders[1].seller = "{'id': 999999999}"
        self.assertTrue(self._fetch(orders[:1])['shipment_pending'])
        orders[1].seller = "{'id': 900000002}"
        other = self.env['res.company'].create({'name': 'Synthetic other company'})
        orders[1].company_id = other
        self.assertTrue(self._fetch(orders[:1])['shipment_pending'])

    def test_split_pack_and_quantity_mismatch_pending(self):
        orders = self._orders()
        orders[1].shipping_id = '900000009'
        self.assertTrue(self._fetch(orders[:1])['shipment_pending'])
        orders[1].shipping_id = '900000001'
        self.routes['items'][1]['quantity'] = 1
        self.assertTrue(self._fetch(orders[:1])['shipment_pending'])

    def test_full_no_sla_flex_and_unknown(self):
        orders = self._orders()
        self.routes['']['logistic']['type'] = 'fulfillment'
        shipment = self._fetch(orders[:1])
        self.assertEqual(shipment.logistic_type, 'fulfillment')
        self.assertNotIn('sla', self.calls)
        self.routes['']['logistic']['type'] = 'self_service'
        self.assertEqual(self._fetch(orders[:1]).logistic_type, 'self_service')
        count = self.business.call_count
        self.routes['']['logistic']['type'] = 'unknown_synthetic'
        self.assertTrue(self._fetch(orders[:1])['shipment_pending'])
        self.assertEqual(self.business.call_count, count)

    def test_history_state_and_optional_substatus(self):
        orders = self._orders()
        shipment = self._fetch(orders[:1])
        shipment.date_returned = '2026-11-01 00:00:00'
        self.routes['']['status'] = 'shipped'
        del self.routes['']['substatus']
        self.routes['history'] = list(reversed(self.routes['history'])) * 2
        vals = shipment._meli_resync_status_vals(self.client)
        self.assertEqual(vals['status'], 'shipped')
        self.assertNotIn('substatus', vals)
        self.assertNotIn('date_returned', vals)
        self.assertEqual(shipment.status, 'ready_to_ship')
        self.routes[''] = (503, {})
        with self.assertRaises(ShipmentContractError):
            shipment._meli_resync_status_vals(self.client)

    def test_cancelled_no_sla_and_invalid_payload(self):
        orders = self._orders()
        self.routes['']['status'] = 'cancelled'
        self.assertEqual(self._fetch(orders[:1]).status, 'cancelled')
        self.assertNotIn('sla', self.calls)
        self.routes[''] = {'id': 900000001, 'status': 'shipped', 'receiver_address': {}}
        self.assertTrue(self._fetch(orders[:1])['shipment_pending'])

    def test_hidden_partial_receiver_and_nulls(self):
        raw = self.routes['']
        raw['destination']['shipping_address'] = None
        self.assertIsNone(self.Model._meli_shipment_receiver(self.client, '900000001', seller_id='900000002'))
        raw['destination']['shipping_address'] = {'street_name': 'Synthetic'}
        self.assertIsNone(self.Model._meli_shipment_receiver(self.client, '900000001', seller_id='900000002'))
        raw['destination']['shipping_address'] = 'invalid'
        with self.assertRaises(ShipmentContractError):
            self.Model._meli_shipment_receiver(self.client, '900000001', seller_id='900000002')

    def test_cost_failure_does_not_write_zero(self):
        orders = self._orders()
        shipment = self._fetch(orders[:1])
        shipment.shipping_receiver_cost = 123
        self.routes['costs'] = (503, {})
        self.assertTrue(self._fetch(orders[:1])['shipment_pending'])
        self.assertEqual(shipment.shipping_receiver_cost, 123)

    def test_cancel_consumer_fails_closed(self):
        sale = self.env['sale.order'].create({'partner_id': self.partner.id})
        result = sale._meli_cancel_fetch(self.client, '/shipments/900000001')
        self.assertEqual(result['status'], 'ready_to_ship')
        for response in [(401, {}), (200, {}), (200, dict(self.routes[''], logistic={'type': 'new'}))]:
            self.routes[''] = response
            self.assertIn('error', sale._meli_cancel_fetch(self.client, '/shipments/900000001'))

    def test_real_order_import_reuses_early_snapshot(self):
        from .test_k03_direcciones_manuales import _order_json, _MPNoDisponible
        oj = _order_json()
        oj.update(id=900000010, seller={'id': 900000002}, shipping={'id': 900000001})
        oj['buyer']['id'] = 900000003
        oj['order_items'][0]['item']['id'] = 'MLA900000030'
        self.product.meli_id = 'MLA900000030'
        self.product.default_code = oj['order_items'][0]['item']['seller_sku']
        self.routes['orders'] = self.routes['orders'][:1]
        self.routes['orders'][0]['pack_id'] = None
        self._items()
        base_get = self._get
        def get(url, **kwargs):
            if '/shipments/' in url:
                return base_get(url, **kwargs)
            path = url.removeprefix('https://example.invalid/proxy')
            if path.endswith('?include_attributes=all'):
                path = path.removesuffix('?include_attributes=all')
            data = {'/orders/900000010': oj,
                    '/orders/900000010/billing_info': {},
                    '/orders/900000010/discounts': {},
                    '/items/MLA900000030': {'id': 'MLA900000030', 'title': 'Synthetic Item'}}
            self.assertIn(path, data)
            response = requests.Response()
            response.status_code = 200
            response._content = json.dumps(data[path]).encode()
            response.url = url
            return response
        self.session.get.side_effect = get
        with patch('odoo.addons.meli_oerp.models.orders.requests.get', return_value=_MPNoDisponible()):
            result = self.env['mercadolibre.orders'].orders_update_order_json(
                {'id': False, 'order_json': deepcopy(oj)}, meli=self.client, config=self.company)
        self.assertFalse(isinstance(result, dict) and result.get('error'), result)
        self.assertEqual(self.calls.count(''), 1)
        shipment = self.Model.search([('shipping_id', '=', '900000001')])
        self.assertEqual(len(shipment), 1)
        self.assertEqual(len(shipment.orders), 1)
        self.assertEqual(len(shipment.shipment_items), 1)

    def test_ambiguous_legacy_binding_rolls_back_fetch(self):
        self.routes['orders'][1].update(item_id=self.routes['orders'][0]['item_id'], variation_id=None)
        self._items()
        orders = self._orders()
        shipment = self._fetch(orders[:1])
        for item in shipment.shipment_items:
            data = json.loads(item.data)
            data.pop('sale_line_id')
            item.data = json.dumps(data)
        self.routes['']['status'] = 'shipped'
        result = self._fetch(orders[:1])
        self.assertTrue(result['shipment_pending'])
        self.assertEqual(shipment.status, 'ready_to_ship')
        self.assertEqual(len(shipment.sale_order.order_line), 2)

    def test_multiple_packs_do_not_create_combined_sale(self):
        self.routes['orders'][1]['pack_id'] = '900000029'
        orders = self._orders()
        self.assertTrue(self._fetch(orders[:1])['shipment_pending'])
        shipment = self.Model.search([('shipping_id', '=', '900000001')])
        self.assertEqual(len(shipment.shipment_items), 2)
        self.assertFalse(shipment.sale_order)

    def test_missing_origin_does_not_invent_sender(self):
        orders = self._orders()
        self.routes['']['origin'] = None
        shipment = self._fetch(orders[:1])
        self.assertFalse(shipment.sender_id)
        self.assertEqual(len(shipment.shipment_items), 2)
        self.assertEqual(json.loads(shipment.shipment_items[0].data)['seller_id'], '900000002')

    def test_cancel_context_error_never_confirms(self):
        sale = self.env['sale.order'].create({'partner_id': self.partner.id, 'meli_order_id': '900000010'})
        self.routes[''] = (503, {})
        ctx = sale._meli_cancel_context(order_json={
            'id': '900000010', 'status': 'cancelled', 'payments': [],
            'shipping': {'id': '900000001'}}, meli=self.client, config=self.company)
        self.assertFalse(ctx['ok'])
        self.assertEqual(sale.state, 'draft')

    def test_passive_producer_no_http(self):
        orders = self._orders()
        self.client.access_token = 'PASIVA'
        shipment = self._fetch(orders[:1])
        self.assertEqual(len(shipment.shipment_items), 2)
        self.assertEqual(shipment.mode, 'custom')
        self.assertFalse(self.calls)

    def test_shipment_lock_without_pack_id(self):
        from ..models.import_lock import _key64, PARALLEL_TAG
        self.routes['orders'] = self.routes['orders'][:1]
        self.routes['orders'][0]['pack_id'] = None
        self._items()
        order = self._orders()
        with self.env.registry.cursor() as other:
            other.execute('SELECT pg_advisory_lock(%s)', (_key64('shipment:900000001'),))
            try:
                result = self._fetch(order)
                self.assertTrue(result['shipment_pending'])
                self.assertIn(PARALLEL_TAG, result['error'])
                self.assertFalse(self.calls)
            finally:
                other.execute('SELECT pg_advisory_unlock_all()')

    def test_changed_members_do_not_duplicate_existing_sale(self):
        orders = self._orders()
        shipment = self._fetch(orders[:1])
        sale = shipment.sale_order
        refs = deepcopy(self.routes['orders'])
        extra = dict(refs[0], order_id='900000099', item_id='MLA900000039')
        self.routes['orders'] = [extra]
        self._orders()
        self.routes['orders'] = refs + [extra]
        self._items()
        result = self._fetch(orders[:1])
        self.assertTrue(result['shipment_pending'])
        self.assertEqual(result['error'], 'shipment_sale_members_changed')
        self.assertEqual(shipment.sale_order, sale)
        self.assertEqual(len(shipment.orders), 2)
        self.assertEqual(len(sale.order_line), 2)
