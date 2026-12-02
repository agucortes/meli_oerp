"""Verify the persisted no-replay marker survives -u; disposable DB only."""
import json
from odoo import fields

KEY = 'acode.price.upgrade_fixture'


def seed(env):
    assert env.cr.dbname.startswith('meli_s02_test_')
    result = {'state': 'pending_verification', 'write_attempted': True,
              'requested_item_id': 'MLA990009999', 'requested_amount': '123.45', 'currency': 'ARS'}
    product = env['product.product'].create({'name': 'Synthetic uncertain price upgrade',
        'meli_id': result['requested_item_id'], 'meli_pub': False,
        'meli_price_error': json.dumps(result), 'meli_price_update': fields.Datetime.now()})
    data = product.read(['meli_id', 'meli_price_error', 'meli_price_update'])[0]
    data['meli_price_update'] = fields.Datetime.to_string(data['meli_price_update'])
    env['ir.config_parameter'].set_param(KEY, json.dumps(data))
    env.cr.commit()
    print('PRICE pending marker seeded', flush=True)


def verify(env):
    assert env.cr.dbname.startswith('meli_s02_test_')
    data = json.loads(env['ir.config_parameter'].get_param(KEY))
    product = env['product.product'].browse(data['id'])
    for field in ('meli_id', 'meli_price_error'):
        assert product[field] == data[field], field
    assert fields.Datetime.to_string(product.meli_price_update) == data['meli_price_update']
    assert product._meli_price_saved_result()['write_attempted'] is True
    print('PRICE pending marker preserved across upgrade', flush=True)
