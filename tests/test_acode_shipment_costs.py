"""S03: synthetic cost evidence; no Odoo and no network."""
from copy import deepcopy
import unittest
from _acode_test_support import block_network, load_pure_module

contract = load_pure_module('acode_s03_contract', 'shipment_contract.py')


class TestShipmentCosts(unittest.TestCase):
    def setUp(self):
        self.addCleanup(block_network().close)
        self.raw = {'receiver': {'user_id': 900000003, 'cost': 20},
                    'senders': [{'user_id': 900000099, 'cost': 30},
                                {'user_id': 900000002, 'cost': 40}]}

    def normalize(self):
        return contract.normalize_shipment_costs(self.raw, '900000002', '900000003')

    def test_sender_selected_by_identity(self):
        result = self.normalize()
        self.assertEqual(result['receiver_cost'], 20)
        self.assertEqual(result['sender']['cost'], 40)
        self.assertNotIn('shipping_seller_cost', result)

    def test_zero_is_evidence(self):
        self.raw['receiver']['cost'] = 0
        self.assertEqual(self.normalize()['receiver_cost'], 0)

    def test_missing_optional_sender_does_not_invent_cost(self):
        for senders in (None, [], [{'user_id': 900000099, 'cost': 0}]):
            self.raw['senders'] = senders
            self.assertIsNone(self.normalize()['sender'])

    def test_absent_receiver_or_cost_is_not_zero(self):
        for raw in ({}, {'receiver': None}, {'receiver': {}}, {'receiver': {'cost': None}}):
            self.raw = raw
            with self.assertRaises(contract.ShipmentContractError):
                self.normalize()

    def test_invalid_amounts_fail(self):
        for cost in (-1, '20', False, float('nan'), float('inf')):
            self.raw['receiver']['cost'] = cost
            with self.assertRaises(contract.ShipmentContractError):
                self.normalize()

    def test_wrong_buyer_fails(self):
        self.raw['receiver']['user_id'] = 900000099
        with self.assertRaises(contract.ShipmentContractError):
            self.normalize()

    def test_duplicate_seller_fails(self):
        self.raw['senders'].append(dict(self.raw['senders'][1]))
        with self.assertRaises(contract.ShipmentContractError):
            self.normalize()

    def test_legacy_cost_details_validated_without_reinterpreting(self):
        self.raw['receiver']['cost_details'] = [{'sender_id': 900000002, 'amount': 10}]
        self.assertEqual(self.normalize()['receiver_cost'], 20)
        for details in ({}, [None], [{'amount': 10}], [{'sender_id': 900000002, 'amount': None}]):
            self.raw['receiver']['cost_details'] = details
            with self.assertRaises(contract.ShipmentContractError):
                self.normalize()

    def test_independent_snapshot(self):
        before = deepcopy(self.raw)
        result = self.normalize()
        result['raw']['receiver']['cost'] = 999
        result['sender']['cost'] = 999
        self.assertEqual(self.raw, before)

    def test_error_body_rejected(self):
        self.raw['error'] = 'forbidden'
        with self.assertRaises(contract.ShipmentContractError):
            self.normalize()
