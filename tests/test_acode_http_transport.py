"""Isolated tests of the actual NoSDK classes, with no Odoo/DB/package import.

Run: <python-with-requests> -B tests/test_acode_http_transport.py
AST extraction follows the existing pure tests' pattern. It compiles the entire
production classes unchanged, not copies of their implementation. It does not
validate Odoo registration, SDK integration or import-time configuration.
"""
import ast
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
import json
import logging
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from urllib.parse import urlencode

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from _acode_test_support import ROOT, block_network


def load_transport():
    source = ROOT / 'models' / 'meli_util.py'
    tree = ast.parse(source.read_text())
    names = {'LoggingRetry', 'MeliConfiguration', 'MeliResponseSnapshot', 'MeliApiNoSDK'}
    nodes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name in names]
    assert len(nodes) == len(names)
    ns = dict(globals(), _logger=logging.getLogger('acode.transport.test'))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), 'exec'), ns)
    return ns['MeliApiNoSDK'], ns['MeliConfiguration']


Client, Configuration = load_transport()


def load_consumer(filename, name):
    """Compile one unchanged consumer, excluding only ORM decorators."""
    path = ROOT / 'models' / filename
    tree = ast.parse(path.read_text())
    matches = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(matches) == 1, name
    node = matches[0]
    node.decorator_list = []
    ns = {'_logger': logging.getLogger('acode.consumer.test')}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), ns)
    return ns[name]


def response(status=200, body=None, headers=None, text=None):
    result = requests.Response()
    result.status_code = status
    result.encoding = 'utf-8'
    result.headers.update(headers or {})
    result._content = (json.dumps(body) if text is None else text).encode()
    result.url = 'https://example.invalid/test'
    return result


class TestHttpTransport(unittest.TestCase):
    def setUp(self):
        self.addCleanup(block_network().close)
        self.session = Mock(spec=requests.Session)
        self.config = SimpleNamespace(host='https://example.invalid/proxy',
                                      get_session=lambda: self.session)
        self.client = Client(self.config)

    def call(self, method):
        if method in ('upload', 'uploadfiles'):
            return getattr(self.client, method)('/test', files={})
        if method == 'authorize':
            return self.client.authorize('FAKE-CODE')
        if method == 'get_refresh_token':
            return self.client.get_refresh_token()
        if method == 'get_user_product_stock_with_version':
            return self.client.get_user_product_stock_with_version('TEST-UP', 'TEST')
        return getattr(self.client, method)('/test')

    def set_responses(self, result=None, error=None):
        for verb in ('get', 'post', 'put', 'delete'):
            method = getattr(self.session, verb)
            method.return_value = result
            method.side_effect = error

    def test_protected_writes_disable_replay_and_restore_adapter(self):
        adapter = HTTPAdapter(max_retries=Retry(total=3, status_forcelist=[429, 503]))
        original = adapter.max_retries
        self.session.get_adapter.return_value = adapter
        for verb in ('put', 'post'):
            def send(url, **kwargs):
                self.assertEqual(adapter.max_retries.total, 0)
                self.assertFalse(kwargs['allow_redirects'])
                self.assertEqual(url, 'https://example.invalid/proxy/items/MLA1')
                return response(200, {'id': 'MLA1'})
            getattr(self.session, verb).side_effect = send
            getattr(self.client, verb + '_mini')('/items/MLA1', {'price': 100}, no_retry=True)
            self.assertIs(adapter.max_retries, original)
            self.assertTrue(self.client.snapshot().ok)
            getattr(self.session, verb).side_effect = requests.Timeout('synthetic')
            getattr(self.client, verb + '_mini')('/items/MLA1', {'price': 100}, no_retry=True)
            self.assertIs(adapter.max_retries, original)
            self.assertEqual(self.client.snapshot().error_kind, 'transport')
        self.session.put.side_effect = None
        self.session.put.return_value = response(200, {})
        self.client.put_mini('/items/MLA1', {'title': 'Synthetic'})
        self.assertTrue(self.session.put.call_args.kwargs['allow_redirects'])
        self.assertIs(adapter.max_retries, original)

    def test_initial_state_is_per_instance(self):
        other = Client(self.config)
        self.assertIsNone(self.client.status_code)
        self.assertIsNone(self.client.snapshot())
        self.client.response_headers['x-version'] = 'x'
        self.assertEqual(other.response_headers, {})

    def test_all_entry_points_capture_real_status_and_reset(self):
        for method in ('get', 'get_mini', 'post', 'post_mini', 'put', 'put_mini',
                       'delete', 'upload', 'uploadfiles', 'authorize',
                       'get_refresh_token', 'get_user_product_stock_with_version'):
            with self.subTest(method=method):
                self.set_responses(response(202, {'accepted': True}, {'Retry-After': '4'}))
                result = self.call(method)
                if method not in ('authorize', 'get_refresh_token', 'get_user_product_stock_with_version'):
                    self.assertIs(result, self.client)
                snapshot = self.client.snapshot()
                self.assertEqual(snapshot.status_code, 202)
                self.assertEqual(snapshot.response_headers['retry-after'], '4')
                self.assertTrue(snapshot.ok)
                self.set_responses(error=requests.Timeout('synthetic timeout'))
                self.call(method)
                self.assertIsNone(self.client.status_code)
                self.assertEqual(self.client.response_headers, {})
                self.assertEqual(self.client.error_kind, 'transport')
                self.assertFalse(self.client.snapshot().ok)
                self.assertFalse(self.client.json_valid)
                self.assertEqual(snapshot.json(), {'accepted': True})
                self.set_responses(response(200, {'recovered': True}))
                self.call(method)
                self.assertIsNone(self.client.error_kind)
                self.assertTrue(self.client.snapshot().ok)

    def test_snapshot_is_independent_of_client_and_other_snapshots(self):
        self.set_responses(response(200, {'nested': {'items': [1]}}, {'X-Version': 'a'}))
        returned = self.client.get('/test')
        first = returned.snapshot()
        self.assertIs(returned.json(), returned.rjson)
        self.assertIs(returned.response, returned.rjson)
        returned.rjson['nested']['items'].append(2)
        returned.response_headers['x-version'] = 'changed'
        self.assertEqual(first.json(), {'nested': {'items': [1]}})
        first.rjson['nested']['items'].append(3)
        first.response_headers['x-version'] = 'external'
        retained = self.client.snapshot()
        self.assertEqual(retained.json(), {'nested': {'items': [1]}})
        self.assertEqual(retained.response_headers, {'x-version': 'a'})
        body = retained.json()
        body['nested']['items'].clear()
        self.assertEqual(retained.json(), {'nested': {'items': [1]}})
        self.set_responses(response(404, {'error': 'not_found'}))
        self.client.get('/next')
        self.assertTrue(retained.ok)
        self.assertFalse(self.client.snapshot().ok)

    def test_headers_are_allowlisted_and_case_insensitive(self):
        self.set_responses(response(429, {'code': 'too_many_requests'}, {
            'Retry-After': '5', 'X-Request-ID': 'test-request',
            'X-Correlation-ID': 'test-correlation', 'Content-Type': 'application/json',
            'Set-Cookie': 'SECRET', 'Authorization': 'SECRET', 'X-Unrelated': 'omit'}))
        self.client.get('/test')
        self.assertEqual(self.client.response_headers, {
            'retry-after': '5', 'x-request-id': 'test-request',
            'x-correlation-id': 'test-correlation', 'content-type': 'application/json'})
        self.assertEqual(self.client.error_kind, 'http')

    def test_http_status_is_not_inferred_from_body(self):
        for status, body in ((400, {}), (401, {'code': 'unauthorized'}),
                             (403, []), (404, {'status': 200}),
                             (429, None), (503, {'error': 'unavailable'}), (302, {})):
            with self.subTest(status=status):
                self.set_responses(response(status, body))
                self.client.get('/test')
                self.assertEqual(self.client.status_code, status)
                self.assertEqual(self.client.rjson, body)
                self.assertEqual(self.client.error_kind, 'http')
                self.assertTrue(self.client.json_valid)
                self.assertFalse(self.client.snapshot().ok)

    def test_non_json_and_empty_bodies_preserve_legacy_payload(self):
        for status, text, kind in ((200, '<html>bad</html>', 'invalid_json'),
                                   (200, '', 'invalid_json'), (503, 'broken', 'http'),
                                   (429, '', 'http'), (204, '', None), (205, '', None)):
            with self.subTest(status=status, text=text):
                self.set_responses(response(status, text=text))
                self.client.get('/test')
                self.assertEqual(self.client.status_code, status)
                self.assertEqual(self.client.error_kind, kind)
                self.assertFalse(self.client.json_valid)
                if status == 429:
                    self.assertEqual(self.client.rjson['error'], 'http_429')
                else:
                    self.assertEqual(self.client.rjson, text)

    def test_api_error_is_distinct_from_warning(self):
        for body, kind in (({'error': 'bad_request'}, 'api'),
                           ({'code': 'unauthorized'}, 'api'),
                           ({'warnings': [{'code': 'item.price.not_modifiable'}]}, None)):
            with self.subTest(body=body):
                self.set_responses(response(200, body))
                self.client.put('/test')
                self.assertEqual(self.client.error_kind, kind)
                self.assertEqual(self.client.rjson, body)

    def test_exception_with_falsey_http_response_keeps_actual_metadata(self):
        error = requests.TooManyRedirects('test', response=response(503, {}, {'Retry-After': '2'}))
        self.set_responses(error=error)
        self.client.get('/test')
        self.assertEqual(self.client.status_code, 503)
        self.assertEqual(self.client.error_kind, 'transport')
        self.assertEqual(self.client.response_headers, {'retry-after': '2'})

    def test_request_host_headers_and_inputs_unchanged(self):
        self.set_responses(response(200, {}))
        params = {'access_token': 'FAKE', 'headers': {'X-Custom': 'yes'},
                  'query': {'offset': 1}, 'timeout': 7}
        extra = {'x-format-new': 'true'}
        expected = deepcopy((params, extra))
        self.client.get('/shipments/900000001', params, extra_headers=extra)
        args, kwargs = self.session.get.call_args
        self.assertEqual(args[0], 'https://example.invalid/proxy/shipments/900000001?offset=1')
        self.assertEqual(kwargs['headers']['Authorization'], 'Bearer FAKE')
        self.assertEqual(kwargs['headers']['x-format-new'], 'true')
        self.assertEqual(kwargs['timeout'], 7)
        self.assertEqual((params, extra), expected)
        body = {'variations': [{'id': 1, 'price': 10}]}
        expected_body = deepcopy(body)
        self.client.put_mini('/items/TEST', body, params)
        self.assertEqual(body, expected_body)
        self.assertEqual(self.session.put.call_count, 1)

    def test_no_added_retry_and_global_policy_preserved(self):
        config = Configuration()
        self.assertEqual(config.retries.total, 3)
        self.assertEqual(config.retries.backoff_factor, 0.5)
        self.assertEqual(config.retries.status_forcelist, [413, 429, 503])
        self.set_responses(error=requests.Timeout('test'))
        self.client.put('/test')
        self.assertEqual(self.session.put.call_count, 1)

    def test_special_return_types_preserved(self):
        self.set_responses(response(200, {'access_token': 'FAKE', 'refresh_token': 'FAKE-REFRESH'}))
        result = self.client.authorize('FAKE')
        self.assertEqual(result['access_token'], self.client.access_token)
        self.assertEqual(self.client.refresh_token, 'FAKE-REFRESH')
        self.set_responses(response(200, {'locations': []}, {'X-Version': '5'}))
        self.assertEqual(self.client.get_user_product_stock_with_version('TEST', 'FAKE'),
                         ({'locations': []}, '5'))

    def test_external_http_is_blocked(self):
        with self.assertRaisesRegex(AssertionError, 'forbidden'):
            requests.get('https://example.invalid/blocked')

    def test_existing_cancel_fetch_order_consumer(self):
        # S02 shipment branch is exercised with ORM; the order branch remains usable.
        fetch = load_consumer('orders.py', '_meli_cancel_fetch')
        owner = SimpleNamespace(_MELI_CANCEL_HTTP_TIMEOUT=5)
        self.set_responses(response(200, {'status': 'paid'}))
        self.assertEqual(fetch(owner, self.client, '/orders/TEST'), {'status': 'paid'})
        self.set_responses(response(404, {'error': 'not_found'}))
        self.assertEqual(fetch(owner, self.client, '/orders/TEST')['error'], 'http_or_transport')
        self.set_responses(response(200, None))
        self.assertEqual(fetch(owner, self.client, '/orders/TEST')['error'], 'empty')
        self.set_responses(error=requests.Timeout('test'))
        self.assertEqual(fetch(owner, self.client, '/orders/TEST')['error'], 'http_or_transport')

    def test_existing_backfill_consumer_uses_real_status(self):
        fetch = load_consumer('product.py', '_meli_backfill_fetch_item')
        for status, body, expected in (
                (200, {'id': 'MLATEST'}, {'id': 'MLATEST'}),
                (403, {'id': 'MLATEST'}, None), (503, {'id': 'MLATEST'}, None),
                (200, {'error': 'not_found'}, None)):
            with self.subTest(status=status):
                self.set_responses(response(status, body))
                self.assertEqual(fetch(None, self.client, 'MLATEST'), expected)
        self.set_responses(error=requests.Timeout('test'))
        self.assertIsNone(fetch(None, self.client, 'MLATEST'))

    def test_existing_change_consumer_receives_http_errors(self):
        fetch = load_consumer('change.py', '_meli_change_get')
        self.set_responses(response(200, {'data': []}))
        self.assertEqual(fetch(self.client, '/test'), {'data': []})
        for status in (401, 429, 503):
            self.set_responses(response(status, {}))
            self.assertEqual(fetch(self.client, '/test')['_http_error'], status)
        # The unchanged consumer uses a 200 fallback for None status. It still
        # receives the legacy error body; T01 does not claim to fix its policy.
        self.set_responses(error=requests.Timeout('test'))
        self.assertEqual(fetch(self.client, '/test')['error'], 'get error')

    def test_existing_auth_classifier_and_refresh_return(self):
        is_auth_error = load_consumer('meli_util.py', 'meli_is_auth_error')
        self.set_responses(response(401, {'code': 'unauthorized', 'message': 'invalid access token'}))
        self.assertTrue(is_auth_error(self.client.get('/users/TEST').json()))
        self.set_responses(response(200, {'access_token': 'FAKE-NEW', 'refresh_token': 'FAKE-REFRESH'}))
        refreshed = self.client.get_refresh_token()
        self.assertEqual(refreshed['access_token'], self.client.access_token)
        self.assertEqual(refreshed['refresh_token'], self.client.refresh_token)
        self.assertFalse(is_auth_error(refreshed))

    def test_existing_sale_terms_consumer_reads_rjson_list(self):
        body = [{'id': 'WARRANTY_TYPE', 'values': [{'id': 'TEST'}]}]
        self.set_responses(response(200, body))
        self.assertEqual(self.client.get_sale_terms(category_id='TEST', sale_term_id='WARRANTY_TYPE'), body[0])
        self.assertIsInstance(self.client.rjson, list)
        self.assertEqual(self.client.rjson[0]['id'], 'WARRANTY_TYPE')

    def test_existing_billing_consumer_with_nosdk_and_extra_headers(self):
        fetch = load_consumer('orders.py', 'get_billing_info')
        normalize = load_consumer('orders.py', '_normalize_billing_info_v2')
        owner_type = type('BillingConsumer', (), {'_normalize_billing_info_v2': normalize})
        body = {'site_id': 'MLA', 'buyer': {'billing_info': {
            'name': 'Persona de prueba', 'identification': {'type': 'DNI', 'number': 'TEST'}}}}
        self.set_responses(response(200, body))
        result = fetch(owner_type(), order_id='900000010', meli=self.client,
                       data={'buyer': {'billing_info': {'id': 'TEST-BILLING'}}}, site_id='MLA')
        self.assertEqual(result['DOC_NUMBER'], 'TEST')
        self.assertEqual(self.session.get.call_count, 1)
        self.assertEqual(self.session.get.call_args.kwargs['headers']['x-version'], '2')


if __name__ == '__main__':
    unittest.main()
