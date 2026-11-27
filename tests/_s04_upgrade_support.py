"""Synthetic persistent fixture and real independent-cursor checks, disposable DB only."""
import json
from odoo import api, SUPERUSER_ID

KEY = 'acode.s04.upgrade_fixture'


def snapshot(env, ids):
    shipment = env['mercadolibre.shipment'].browse(ids['shipment'])
    sale = env['sale.order'].browse(ids['sale'])
    partner = env['res.partner'].browse(ids['delivery'])
    return {
        'shipment': shipment.read(['shipping_id', 'tracking_number', 'shipping_cost',
            'shipping_list_cost', 'shipping_receiver_cost', 'order_cost', 'base_cost',
            'receiver_address_line', 'orders', 'shipment_items'])[0],
        'sale': sale.read(['partner_shipping_id', 'partner_invoice_id', 'meli_shipment', 'order_line'])[0],
        'delivery': partner.read(['street', 'zip', 'meli_address_sync_hash'])[0],
        'line': sale.order_line.read(['product_uom_qty', 'price_unit']),
        'binding': shipment.shipment_items.read(['order_id', 'item_id', 'variation_id', 'data']),
        'pricelist': env.company.mercadolibre_pricelist.id,
    }


def seed(env):
    assert env.cr.dbname.startswith('meli_s02_test_')
    partner = env['res.partner'].create({'name': 'S04 upgrade buyer', 'street': 'Fiscal 10'})
    delivery = env['res.partner'].with_context(acode_meli_delivery_address=True).create({
        'name': 'S04 upgrade delivery', 'type': 'delivery', 'parent_id': partner.id,
        'street': 'Synthetic automatic 20', 'zip': '5000'})
    delivery._meli_address_mark_synced()
    delivery.street = 'Manual protected 30'
    product = env['product.product'].create({'name': 'S04 upgrade item', 'type': 'consu',
                                            'taxes_id': [(5, 0, 0)]})
    pricelist = env['product.pricelist'].create({'name': 'S04 upgrade list'})
    env.company.mercadolibre_pricelist = pricelist
    order = env['mercadolibre.orders'].create({'name': 'S04 upgrade order', 'order_id': '990000010',
        'company_id': env.company.id, 'shipping_id': '990000001', 'seller': "{'id': 990000002}"})
    sale = env['sale.order'].create({'partner_id': partner.id, 'partner_shipping_id': delivery.id,
        'partner_invoice_id': partner.id, 'meli_order_id': order.order_id,
        'meli_orders': [(6, 0, order.ids)], 'order_line': [(0, 0, {
            'product_id': product.id, 'product_uom_qty': 2, 'price_unit': 123.45})]})
    order.sale_order = sale
    shipment = env['mercadolibre.shipment'].create({'name': 'S04 upgrade shipment',
        'shipping_id': '990000001', 'order': order.id, 'orders': [(6, 0, order.ids)],
        'sale_order': sale.id, 'sender_id': '990000002', 'status': 'ready_to_ship',
        'mode': 'me2', 'logistic_type': 'drop_off', 'tracking_number': 'S04-BEFORE-UPGRADE',
        'shipping_cost': 71, 'shipping_list_cost': 81, 'shipping_receiver_cost': 91,
        'order_cost': 999, 'base_cost': 111, 'receiver_address_line': 'Remote 40'})
    sale.meli_shipment = shipment
    env['mercadolibre.shipment.item'].create({'shipment_id': shipment.id, 'order_id': order.order_id,
        'item_id': 'MLA990000030', 'variation_id': False, 'description': 'S04 upgrade item',
        'data': json.dumps({'requested_quantity': 2, 'sale_line_id': sale.order_line.id})})
    wh = env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)
    picking = env['stock.picking'].create({'sale_id': sale.id, 'partner_id': delivery.id,
        'picking_type_id': wh.out_type_id.id, 'location_id': wh.lot_stock_id.id,
        'location_dest_id': env.ref('stock.stock_location_customers').id,
        'carrier_tracking_ref': 'S04-BEFORE-UPGRADE'})
    ids = {'shipment': shipment.id, 'sale': sale.id, 'delivery': delivery.id, 'picking': picking.id}
    # Represent an existing installation's old menu placement before -u.
    env.ref('meli_oerp.menu_meli').parent_id = env.ref('sale.sale_menu_root')
    env.ref('meli_oerp.menu_meli_oerp_pricelist_items').active = True
    env['ir.config_parameter'].set_param(KEY, json.dumps({'ids': ids, 'snapshot': snapshot(env, ids)}))
    env.cr.commit()
    print('S04 persistent synthetic fixture committed', flush=True)


def verify(env):
    assert env.cr.dbname.startswith('meli_s02_test_')
    saved = json.loads(env['ir.config_parameter'].get_param(KEY))
    ids = saved['ids']
    # JSON normalizes tuples (Many2one read values) in both snapshots.
    assert json.loads(json.dumps(snapshot(env, ids))) == saved['snapshot'], 'Upgrade changed business data'
    assert not env.ref('meli_oerp.menu_meli').parent_id
    assert not env.ref('meli_oerp.menu_meli_oerp_pricelist_items').active
    assert env['res.partner'].browse(ids['delivery'])._meli_address_manually_edited()
    env.cr.commit()
    shipment_id = ids['shipment']
    orders = env['mercadolibre.orders']
    # Real second connection: the refresh must skip a shipment locked by another import.
    with env.registry.cursor() as lock:
        lock.execute('SELECT id FROM mercadolibre_shipment WHERE id=%s FOR UPDATE', (shipment_id,))
        assert orders._meli_apply_shipment_refresh({shipment_id: {'tracking_number': 'SHOULD-NOT-WRITE'}}) == 0
    env.cr.commit()
    assert orders._meli_apply_shipment_refresh({shipment_id: {'tracking_number': 'S04-AFTER-UPGRADE'}}) == 1
    # Verify from another connection, not stale cache/snapshot in the caller.
    with env.registry.cursor() as cr:
        fresh = api.Environment(cr, SUPERUSER_ID, {})
        assert fresh['mercadolibre.shipment'].browse(shipment_id).tracking_number == 'S04-AFTER-UPGRADE'
        assert fresh['stock.picking'].browse(ids['picking']).carrier_tracking_ref == 'S04-AFTER-UPGRADE'
        assert fresh['mercadolibre.shipment'].browse(shipment_id).shipping_receiver_cost == 91
        assert fresh['res.partner'].browse(ids['delivery']).street == 'Manual protected 30'
    print('S04 upgrade data preservation + real cursor lock/refresh: PASS', flush=True)
