"""S02 standalone contract/header tests; ORM consumers have their own suite."""
import ast
from copy import deepcopy
import logging
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import requests
from _acode_test_support import ROOT, block_network, fixture, load_pure_module
from test_acode_http_transport import Client, response

contract = load_pure_module('s02_contract', 'shipment_contract.py')


def load_model():
    tree = ast.parse((ROOT / 'models/shipment.py').read_text())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'mercadolibre_shipment')
    names = {'_meli_get_shipment_resource', '_meli_shipment_resource_json', '_meli_shipment_receiver'}
    nodes = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in names]
    ns = dict(vars(contract), deepcopy=deepcopy, _logger=logging.getLogger('s02.test'))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'shipment.py', 'exec'), ns)
    return type('ShipmentMethods', (), {n: ns[n] for n in names})


class TestShipmentResources(unittest.TestCase):
    def setUp(self):
        self.addCleanup(block_network().close)
        self.model = load_model()()
        self.session = Mock(spec=requests.Session)
        self.client = Client(SimpleNamespace(host='https://example.invalid/proxy', get_session=lambda: self.session))
        self.client.access_token = 'SYNTHETIC'
        self.session.get.return_value = response(200, fixture('shipment'))

    def test_every_resource_headers_and_independent_snapshot(self):
        headers = {'Accept': 'application/json', 'X-Test': 'yes', 'x-format-new': 'false'}
        first = self.model._meli_get_shipment_resource(self.client, '900000001', headers=headers)
        for suffix in ('items', 'orders', 'costs', 'history', 'lead_time', 'sla'):
            self.session.get.return_value = response(200, [])
            self.model._meli_get_shipment_resource(self.client, '900000001', suffix, headers=headers)
            args = self.session.get.call_args
            self.assertEqual(args.args[0], 'https://example.invalid/proxy/shipments/900000001/' + suffix)
            h = args.kwargs['headers']
            self.assertEqual(h['Authorization'], 'Bearer SYNTHETIC')
            self.assertEqual(h['x-format-new'], 'true')
            self.assertEqual(h.get('X-New-Domain'), 'true' if suffix == 'orders' else None)
        self.assertEqual(headers['x-format-new'], 'false')
        self.assertEqual(first.json()['id'], 900000001)
        self.client.get('/items/MLASYNTHETIC')
        self.assertNotIn('x-format-new', self.session.get.call_args.kwargs['headers'])

    def test_cache_is_operation_and_client_scoped(self):
        cache = {}
        a = self.model._meli_get_shipment_resource(self.client, '900000001', cache=cache)
        a.rjson['status'] = 'changed'
        b = self.model._meli_get_shipment_resource(self.client, '900000001', cache=cache)
        self.assertEqual(b.json()['status'], 'ready_to_ship')
        self.assertEqual(self.session.get.call_count, 1)
        self.model._meli_get_shipment_resource(self.client, '900000001', cache={})
        self.assertEqual(self.session.get.call_count, 2)

    def test_http_failure_not_empty_success(self):
        for status in (204, 401, 403, 404, 429, 500, 503):
            with self.subTest(status=status):
                self.session.get.return_value = response(status, [], text='' if status == 204 else None)
                with self.assertRaises(contract.ShipmentContractError):
                    self.model._meli_shipment_resource_json(self.client, '900000001', 'orders')
        self.session.get.side_effect = requests.Timeout('synthetic')
        with self.assertRaises(contract.ShipmentContractError):
            self.model._meli_shipment_resource_json(self.client, '900000001')

    def test_invalid_json_and_legacy_are_rejected(self):
        self.session.get.return_value = response(200, text='<html>synthetic</html>')
        with self.assertRaises(contract.ShipmentContractError):
            self.model._meli_shipment_resource_json(self.client, '900000001')
        self.session.get.return_value = response(200, {'id': 900000001, 'status': 'shipped', 'receiver_address': {}})
        with self.assertRaises(contract.ShipmentContractError):
            self.model._meli_shipment_receiver(self.client, '900000001')

    def test_unsupported_client_never_calls_get(self):
        client = SimpleNamespace(get=Mock())
        with self.assertRaises(contract.ShipmentContractError):
            self.model._meli_get_shipment_resource(client, '900000001')
        client.get.assert_not_called()

    def test_join_same_item_different_orders(self):
        refs = fixture('shipment_orders')
        refs[1].update(item_id=refs[0]['item_id'], variation_id=None)
        relations = contract.normalize_shipment_orders(refs, 900000002)
        items = [{'item_id': refs[0]['item_id'], 'variation_id': None, 'quantity': 3}]
        joined = contract.associate_shipment_items(relations, items, 900000002)
        self.assertEqual([r['requested_quantity'] for r in joined], [1, 2])
        self.assertEqual(len({r['order_id'] for r in joined}), 2)
        self.assertEqual(joined[0]['description'], refs[0]['item_id'])
        self.assertNotIn('order_id', items[0])

    def test_join_inconsistent_quantity_or_seller(self):
        refs = fixture('shipment_orders')[:1]
        relations = contract.normalize_shipment_orders(refs, 900000002)
        row = {'item_id': refs[0]['item_id'], 'variation_id': None, 'quantity': 2}
        with self.assertRaises(contract.ShipmentContractError):
            contract.associate_shipment_items(relations, [row], 900000002)
        row.update(quantity=1, sender_id=999)
        with self.assertRaises(contract.ShipmentContractError):
            contract.associate_shipment_items(relations, [row], 900000002)

    def test_hidden_receiver_and_seller_mismatch(self):
        raw = fixture('shipment')
        raw['destination']['shipping_address'] = None
        self.session.get.return_value = response(200, raw)
        self.assertIsNone(self.model._meli_shipment_receiver(self.client, '900000001', seller_id='900000002'))
        with self.assertRaises(contract.ShipmentContractError):
            self.model._meli_shipment_receiver(self.client, '900000001', seller_id='999')

    def test_unknown_logistics_never_actionable(self):
        for field, value in [('type', 'unknown'), ('direction', 'return'), ('mode', None), ('mode', 'unknown')]:
            raw = fixture('shipment')
            raw['logistic'][field] = value
            self.assertFalse(contract.shipment_actionable(contract.normalize_shipment(raw)))

if __name__ == '__main__':
    unittest.main()
