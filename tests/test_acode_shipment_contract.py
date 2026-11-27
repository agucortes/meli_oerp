"""Pure shipment contract tests. Run: python3.12 -B tests/test_acode_shipment_contract.py"""
from copy import deepcopy
from datetime import datetime
import json
import socket
import unittest

from _acode_test_support import block_network, fixture, load_pure_module


contract = load_pure_module('acode_shipment_contract', 'shipment_contract.py')
Error = contract.ShipmentContractError


class TestShipmentContract(unittest.TestCase):
    def setUp(self):
        self.addCleanup(block_network().close)
        self.shipment = fixture('shipment')

    def normalize(self):
        return contract.normalize_shipment(self.shipment, expected_id=900000001)

    def test_new_structure_maps_address_logistic_method_tracking_and_dates(self):
        result = self.normalize()
        values = result['values']
        expected = {
            'shipping_id': '900000001', 'status': 'ready_to_ship',
            'substatus': 'ready_to_print', 'site_id': 'MLA',
            'mode': 'me2', 'logistic_type': 'drop_off',
            'receiver_id': '900000003', 'receiver_address_id': '900000004',
            'receiver_address_name': 'Persona de prueba',
            'receiver_address_line': 'Calle de Prueba 123',
            'receiver_street_number': '123', 'receiver_zip_code': '5000',
            'receiver_state_code': 'AR-X', 'receiver_country_code': 'AR',
            'receiver_latitude': 0, 'receiver_longitude': 0,
            'shipping_cost': 100, 'shipping_list_cost': 150,
            'shipping_method_id': '900001', 'shipping_method_name': 'Entrega de prueba',
            'shipping_mode': 'Entrega de prueba', 'shipping_method_deliver_to': 'address',
            'date_created': datetime(2026, 11, 25, 13),
            'last_updated': datetime(2026, 11, 25, 13, 5),
            'tracking_number': 'TRACK-TEST-001', 'sender_id': '900000002'}
        self.assertEqual({k: values[k] for k in expected}, expected)
        self.assertEqual(result['logistic']['direction'], 'forward')
        self.assertEqual(result['warnings'], [])
        self.assertNotIn('receiver_address_phone', values)
        for key in ('order_cost', 'base_cost', 'order_id', 'status_history_json', 'estimated_handling_limit'):
            self.assertNotIn(key, values)

    def test_partial_address_does_not_invent_locality(self):
        self.shipment['destination']['shipping_address'] = {
            'address_line': 'Calle de prueba', 'city': None, 'state': {'id': None},
            'country': None, 'zip_code': None}
        result = self.normalize()
        self.assertEqual(result['receiver']['address_line'], 'Calle de prueba')
        self.assertIn('destination.address_incomplete', result['warnings'])
        for key in ('receiver_city', 'receiver_state_code', 'receiver_country', 'receiver_zip_code'):
            self.assertNotIn(key, result['values'])

    def test_absent_null_and_empty_address_are_distinct_from_malformed(self):
        for address in (None, {}):
            with self.subTest(address=address):
                self.shipment['destination']['shipping_address'] = address
                result = self.normalize()
                if address is None:
                    self.assertIsNone(result['receiver'])
                    self.assertIn('destination.address_unavailable', result['warnings'])
                else:
                    self.assertIsInstance(result['receiver'], dict)
                    self.assertIn('destination.address_incomplete', result['warnings'])
                self.assertNotIn('receiver_address_line', result['values'])
        del self.shipment['destination']['shipping_address']
        self.assertIsNone(self.normalize()['receiver'])
        for bad in ('secret private street', [], False, 42):
            self.shipment['destination']['shipping_address'] = bad
            with self.assertRaises(Error) as raised:
                self.normalize()
            self.assertEqual(raised.exception.path, 'destination.shipping_address')
            self.assertNotIn('secret private street', str(raised.exception))

    def test_name_and_phone_are_read_only_from_destination(self):
        dest = self.shipment['destination']
        dest['receiver_phone'] = '000-TEST'
        dest['shipping_address']['receiver_name'] = 'Wrong nested name'
        dest['shipping_address']['receiver_phone'] = 'Wrong nested phone'
        dest['comments'] = 'Delivery instructions'
        dest['shipping_address']['comment'] = 'Address detail'
        result = self.normalize()
        self.assertEqual(result['receiver']['receiver_name'], 'Persona de prueba')
        self.assertEqual(result['values']['receiver_address_phone'], '000-TEST')
        self.assertEqual(result['values']['comments'], 'Delivery instructions')
        self.assertEqual(result['values']['receiver_address_comment'], 'Address detail')
        dest['receiver_phone'] = 'XXXX'
        self.assertNotIn('receiver_address_phone', self.normalize()['values'])

    def test_origin_is_not_destination(self):
        self.shipment['origin']['shipping_address'] = {
            'address_id': 900005, 'address_line': 'Depósito de prueba 1',
            'country': {'id': 'AR', 'name': 'Argentina'}, 'latitude': 0}
        values = self.normalize()['values']
        self.assertEqual(values['sender_address_line'], 'Depósito de prueba 1')
        self.assertEqual(values['receiver_address_line'], 'Calle de Prueba 123')
        self.assertEqual(values['sender_address_id'], '900005')

    def test_full_flex_and_cross_docking_share_contract(self):
        for logistic_type in ('fulfillment', 'self_service', 'cross_docking', 'xd_drop_off'):
            with self.subTest(logistic_type=logistic_type):
                self.shipment['logistic']['type'] = logistic_type
                result = self.normalize()
                self.assertEqual(result['values']['logistic_type'], logistic_type)
                self.assertEqual(result['warnings'], [])

    def test_unknown_logistic_values_are_retained_with_warning(self):
        self.shipment['logistic'] = {'mode': 'future_mode', 'type': 'future_type', 'direction': 'return'}
        result = self.normalize()
        self.assertEqual(result['values']['logistic_type'], 'future_type')
        self.assertEqual(result['logistic']['direction'], 'return')
        self.assertIn('logistic.type_unknown', result['warnings'])
        self.assertIn('logistic.direction_requires_review', result['warnings'])

    def test_missing_logistic_never_defaults(self):
        for missing in (None, {}):
            self.shipment['logistic'] = missing
            result = self.normalize()
            self.assertNotIn('logistic_type', result['values'])
            self.assertNotIn('mode', result['values'])
            self.assertIn('logistic.type_missing', result['warnings'])

    def test_optional_nodes_null_do_not_clear_existing_values(self):
        for key in ('destination', 'origin', 'source', 'lead_time', 'logistic'):
            self.shipment[key] = None
        self.shipment.update(date_created=None, last_updated=None, tracking_number=None, substatus=None)
        values = self.normalize()['values']
        self.assertNotIn('date_created', values)
        self.assertNotIn('tracking_number', values)
        self.assertNotIn('shipping_cost', values)
        self.assertFalse(values['substatus'])  # explicit null clears current substatus
        del self.shipment['substatus']
        self.assertNotIn('substatus', self.normalize()['values'])

    def test_invalid_optional_node_types_are_rejected(self):
        for key in ('destination', 'origin', 'source', 'lead_time', 'logistic'):
            for value in ([], '', False):
                with self.subTest(key=key, value=value):
                    data = fixture('shipment')
                    data[key] = value
                    with self.assertRaises(Error):
                        contract.normalize_shipment(data)
        self.shipment['destination']['shipping_address']['city'] = []
        with self.assertRaises(Error):
            self.normalize()

    def test_required_identity_status_and_expected_id(self):
        for key, value in (('id', None), ('id', False), ('id', 0), ('id', 1.5),
                           ('status', None), ('status', ''), ('status', [])):
            with self.subTest(key=key, value=value):
                data = fixture('shipment')
                data[key] = value
                with self.assertRaises(Error):
                    contract.normalize_shipment(data)
        with self.assertRaises(Error) as raised:
            contract.normalize_shipment(self.shipment, '900000099')
        self.assertEqual(raised.exception.code, 'id_mismatch')

    def test_legacy_and_error_payloads_are_not_fallbacks(self):
        for bad in (None, [], '<html/>', {'error': 'not_found'}, {'code': 'unauthorized'}):
            with self.subTest(bad=bad), self.assertRaises(Error):
                contract.normalize_shipment(bad)
        for key in ('receiver_address', 'sender_address', 'shipping_option', 'logistic_type'):
            data = fixture('shipment')
            data[key] = {}
            with self.assertRaises(Error) as raised:
                contract.normalize_shipment(data)
            self.assertEqual(raised.exception.code, 'legacy_format_not_supported')

    def test_dates_are_utc_with_precision_and_explicit_timezone(self):
        for value in ('2026-11-25T10:05:00.123456-03:00',
                      '2026-11-25T13:05:00.123456Z', '2026-11-25T15:05:00.123456+02:00'):
            self.assertEqual(contract.normalize_datetime(value), datetime(2026, 11, 25, 13, 5, 0, 123456))
        self.assertIsNone(contract.normalize_datetime(None))
        for bad in ('', '2026-11-25', '2026-11-25T10:00:00', '2026-02-30T00:00:00Z', 123, False):
            with self.subTest(bad=bad), self.assertRaises(Error):
                contract.normalize_datetime(bad)

    def test_lead_time_all_mapped_dates_and_optional_fields(self):
        lead = self.shipment['lead_time']
        date = '2026-11-25T10:00:00-03:00'
        lead.update(cost=0, list_cost=0, service_id=123, cost_type='free',
                    estimated_delivery_time={'date': date, 'pay_before': date, 'type': 'known',
                                             'shipping': 0, 'handling': 1, 'unit': 'hour',
                                             'offset': {'date': date}},
                    pickup_promise={'from': date, 'to': None}, delay=['shipping_delayed'])
        for key in ('estimated_delivery_extended', 'estimated_delivery_limit',
                    'estimated_delivery_final', 'buffering', 'estimated_schedule_limit'):
            lead[key] = {'date': date}
        lead['estimated_handling_limit'] = {'date': date}  # deprecated: intentionally not mapped
        values = self.normalize()['values']
        for field in ('estimated_delivery_date', 'estimated_pay_before', 'estimated_delivery_offset_date',
                      'estimated_delivery_extended', 'estimated_delivery_limit', 'estimated_delivery_final',
                      'estimated_buffering_date', 'estimated_schedule_limit', 'pickup_promise_from'):
            self.assertEqual(values[field], datetime(2026, 11, 25, 13))
        self.assertNotIn('pickup_promise_to', values)
        self.assertNotIn('estimated_handling_limit', values)
        self.assertEqual(values['shipping_cost'], 0)
        self.assertEqual(values['estimated_delivery_shipping'], 0)
        self.assertEqual(values['delay'], 'shipping_delayed')

    def test_invalid_numeric_fields_and_nested_lead_time(self):
        for value in (False, '100', float('nan'), float('inf'), []):
            self.shipment['lead_time']['cost'] = value
            with self.subTest(value=value), self.assertRaises(Error):
                self.normalize()
        self.shipment = fixture('shipment')
        self.shipment['lead_time']['buffering'] = 'tomorrow'
        with self.assertRaises(Error):
            self.normalize()

    def test_pure_and_result_mutations_are_independent(self):
        before = deepcopy(self.shipment)
        first = self.normalize()
        first['receiver']['country']['name'] = 'Changed'
        first['logistic']['warnings'].append('changed')
        second = self.normalize()
        self.assertEqual(self.shipment, before)
        self.assertEqual(second['receiver']['country']['name'], 'Argentina')
        self.assertNotIn('changed', second['warnings'])

    def test_unknown_status_is_retained(self):
        self.shipment['status'] = 'future_status'
        self.shipment['substatus'] = 'future_substatus'
        self.assertEqual(self.normalize()['values']['status'], 'future_status')

    def test_network_and_dns_are_blocked(self):
        with self.assertRaisesRegex(AssertionError, 'forbidden'):
            socket.create_connection(('example.invalid', 443))
        with self.assertRaisesRegex(AssertionError, 'forbidden'):
            socket.getaddrinfo('example.invalid', 443)


class TestShipmentOrders(unittest.TestCase):
    def setUp(self):
        self.addCleanup(block_network().close)
        self.rows = fixture('shipment_orders')

    def normalize(self):
        return contract.normalize_shipment_orders(self.rows, 900000002)

    def test_new_orders_contract(self):
        result = self.normalize()
        self.assertEqual(result['order_ids'], ['900000010', '900000011'])
        self.assertEqual(result['pack_ids'], ['900000020'])
        self.assertIsNone(result['references'][0]['variation_id'])
        self.assertEqual(result['references'][1]['variation_id'], '900000040')
        self.assertEqual(result['references'][1]['requested_quantity'], 2)

    def test_multiple_rows_per_order_and_same_item_in_different_orders(self):
        self.rows.append(dict(self.rows[0], item_id='MLA900000099'))
        self.rows.append(dict(self.rows[0], order_id='900000012', pack_id='900000021'))
        result = self.normalize()
        self.assertEqual(len(result['references']), 4)
        self.assertEqual(len(result['order_ids']), 3)
        self.assertEqual(len(result['pack_ids']), 2)

    def test_exact_duplicates_are_not_summed(self):
        self.rows.append(deepcopy(self.rows[0]))
        result = self.normalize()
        self.assertEqual(len(result['references']), 2)
        self.assertEqual(result['references'][0]['requested_quantity'], 1)

    def test_pack_absent_and_null_are_accepted_without_inference(self):
        del self.rows[0]['pack_id']
        self.rows[1]['pack_id'] = None
        result = self.normalize()
        self.assertEqual(result['order_ids'], ['900000010', '900000011'])
        self.assertEqual(result['pack_ids'], [])
        self.assertTrue(all(r['pack_id'] is None for r in result['references']))

    def test_invalid_present_pack_is_not_treated_as_absent(self):
        for value in ('', False, {}, [], 1.5, 0):
            with self.subTest(value=value):
                self.rows[0]['pack_id'] = value
                with self.assertRaises(Error):
                    self.normalize()

    def test_duplicate_reference_with_partial_pack_keeps_explicit_pack(self):
        known = self.rows[0]
        partial = dict(known, pack_id=None)
        for rows in ([known, partial], [partial, known]):
            with self.subTest(rows=rows):
                result = contract.normalize_shipment_orders(rows, 900000002)
                self.assertEqual(len(result['references']), 1)
                self.assertEqual(result['references'][0]['pack_id'], '900000020')
                self.assertEqual(result['references'][0]['requested_quantity'], 1)

    def test_partial_pack_on_other_line_is_not_filled_from_another_reference(self):
        known = self.rows[0]
        partial = dict(known, item_id='MLA900000099', pack_id=None)
        for rows in ([known, partial], [partial, known]):
            result = contract.normalize_shipment_orders(rows, 900000002)
            self.assertEqual(result['pack_ids'], ['900000020'])
            refs = {r['item_id']: r for r in result['references']}
            self.assertIsNone(refs['MLA900000099']['pack_id'])

    def test_partial_pack_does_not_hide_conflicting_known_packs(self):
        known = self.rows[0]
        rows = [known, dict(known, item_id='MLA900000099', pack_id=None),
                dict(known, item_id='MLA900000098', pack_id='900000021')]
        with self.assertRaises(Error) as raised:
            contract.normalize_shipment_orders(rows, 900000002)
        self.assertEqual(raised.exception.code, 'conflicting_order_pack')

    def test_conflicting_quantity_user_product_and_pack_raise(self):
        for key, value in (('requested_quantity', 99), ('user_product_id', 'MLAU900001'),
                           ('pack_id', '900000099')):
            with self.subTest(key=key):
                rows = fixture('shipment_orders')
                rows.append(dict(rows[0], **{key: value}))
                with self.assertRaises(Error):
                    contract.normalize_shipment_orders(rows, 900000002)

    def test_wrong_seller_rejected_without_partial_result(self):
        self.rows[1]['seller_id'] = 900000099
        with self.assertRaises(Error) as raised:
            self.normalize()
        self.assertEqual(raised.exception.code, 'seller_mismatch')

    def test_empty_list_is_not_null_or_error(self):
        result = contract.normalize_shipment_orders([], 900000002)
        self.assertEqual(result, {'references': [], 'order_ids': [], 'pack_ids': []})
        for bad in (None, {}, {'error': 'not_found'}, [None], [False]):
            with self.subTest(bad=bad), self.assertRaises(Error):
                contract.normalize_shipment_orders(bad, 900000002)

    def test_missing_or_invalid_required_fields(self):
        for key, value in (('order_id', None), ('item_id', ''), ('seller_id', False),
                           ('variation_id', {}), ('requested_quantity', None),
                           ('requested_quantity', 0), ('requested_quantity', -1),
                           ('requested_quantity', True), ('requested_quantity', 1.5),
                           ('requested_quantity', '1')):
            with self.subTest(key=key, value=value):
                rows = fixture('shipment_orders')
                rows[0][key] = value
                with self.assertRaises(Error):
                    contract.normalize_shipment_orders(rows, 900000002)

    def test_input_and_output_independence(self):
        before = deepcopy(self.rows)
        result = self.normalize()
        result['references'][0]['requested_quantity'] = 10
        self.assertEqual(self.rows, before)


class TestShipmentHistory(unittest.TestCase):
    def setUp(self):
        self.addCleanup(block_network().close)

    def test_unordered_history_first_transition_and_print(self):
        events = fixture('shipment_history')
        events += [{'status': 'handling', 'substatus': None, 'date': '2026-11-25T11:00:00-03:00'},
                   {'status': 'ready_to_ship', 'substatus': 'printed', 'date': '2026-11-25T15:00:00Z'}]
        before = deepcopy(events)
        result = contract.normalize_history(events)
        self.assertEqual(result['values']['date_handling'], datetime(2026, 11, 25, 13))
        self.assertEqual(result['values']['date_first_printed'], datetime(2026, 11, 25, 14))
        self.assertEqual(result['events'][0]['status'], 'handling')
        self.assertEqual(json.loads(result['values']['status_history_json'])[0]['date'], '2026-11-25T13:00:00Z')
        self.assertNotIn('status', result['values'])
        self.assertEqual(events, before)

    def test_unknown_status_kept_and_no_inferred_visit(self):
        events = [{'status': 'future_status', 'substatus': 'future_substatus', 'date': '2026-11-25T13:00:00Z'},
                  {'status': 'shipped', 'substatus': 'receiver_absent', 'date': '2026-11-25T14:00:00Z'}]
        result = contract.normalize_history(events)
        self.assertEqual(result['events'][0]['status'], 'future_status')
        self.assertNotIn('date_first_visit', result['values'])
        self.assertNotIn('date_first_printed', result['values'])

    def test_undocumented_visit_substatus_is_preserved_without_inference(self):
        result = contract.normalize_history([{'status': 'shipped', 'substatus': 'first_visit',
                                              'date': '2026-11-25T13:00:00Z'}])
        self.assertNotIn('date_first_visit', result['values'])
        self.assertEqual(result['events'][0]['substatus'], 'first_visit')

    def test_return_events_do_not_infer_legacy_return_date(self):
        for status, substatus in (
                ('not_delivered', 'returned'), ('not_delivered', 'returned_to_warehouse'),
                ('not_delivered', 'returned_to_hub'), ('not_delivered', 'returned_to_agency'),
                ('not_delivered', 'returning_to_sender'), ('returned', None),
                ('delivered', None)):
            with self.subTest(status=status, substatus=substatus):
                result = contract.normalize_history([{'status': status, 'substatus': substatus,
                                                      'date': '2026-11-25T13:00:00Z'}])
                self.assertNotIn('date_returned', result['values'])
                self.assertEqual(result['events'][0]['status'], status)
                self.assertEqual(result['events'][0]['substatus'], substatus)
                self.assertEqual(result['events'][0]['date'], datetime(2026, 11, 25, 13))

    def test_empty_history_has_no_derived_dates(self):
        self.assertEqual(contract.normalize_history([]),
                         {'events': [], 'values': {'status_history_json': '[]'}})

    def test_invalid_history_shape_status_date(self):
        for bad in (None, {}, [None], [{'status': 'handling'}],
                    [{'status': None, 'date': '2026-11-25T13:00:00Z'}],
                    [{'status': 'handling', 'date': '2026-11-25T13:00:00'}],
                    [{'status': 'handling', 'substatus': [], 'date': '2026-11-25T13:00:00Z'}]):
            with self.subTest(bad=bad), self.assertRaises(Error):
                contract.normalize_history(bad)


if __name__ == '__main__':
    unittest.main()
