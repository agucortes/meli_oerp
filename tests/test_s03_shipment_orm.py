"""S03 consumers exercised through real fetch_shipment, delivery and picking writes."""
from copy import deepcopy
from contextlib import nullcontext
from unittest.mock import Mock, patch

from odoo.tests import tagged
from .test_s02_shipment_orm import TestAcodeShipmentS02


@tagged('post_install', '-at_install', '-acode_s02', 'acode_s03')
class TestAcodeShipmentS03(TestAcodeShipmentS02):
    _mock_shipping_business = False

    def setUp(self):
        super().setUp()
        self.company.mercadolibre_cron_get_orders_shipment_client = True
        self.company.mercadolibre_order_total_config = 'paid_amount'
        self.shipping_product = self.env['product.product'].create({
            'name': 'Synthetic Shipping', 'type': 'service', 'taxes_id': [(5, 0, 0)],
            'company_id': self.company.id})
        self.carrier = self.env['delivery.carrier'].create({
            'name': self.routes['']['tracking_method'], 'product_id': self.shipping_product.id,
            'company_id': self.company.id})

    def _import(self):
        orders = self._orders()
        shipment = self._fetch(orders[:1])
        self.assertFalse(isinstance(shipment, dict), shipment)
        self.assertTrue(shipment.sale_order)
        return orders, shipment, shipment.sale_order

    def _picking(self, sale):
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.company.id)], limit=1)
        return self.env['stock.picking'].create({
            'partner_id': sale.partner_shipping_id.id, 'sale_id': sale.id,
            'picking_type_id': warehouse.out_type_id.id, 'location_id': warehouse.lot_stock_id.id,
            'location_dest_id': self.env.ref('stock.stock_location_customers').id,
            'company_id': self.company.id})

    def test_real_standard_flex_full_and_reimport(self):
        orders, shipment, sale = self._import()
        delivery = sale.partner_shipping_id
        self.assertEqual(delivery.type, 'delivery')
        self.assertEqual(delivery.street, 'Calle de Prueba 123')
        self.assertEqual(sale.partner_invoice_id, self.partner)
        self.assertFalse(self.partner.street)
        for logistic in ('drop_off', 'self_service', 'fulfillment'):
            self.routes['']['logistic']['type'] = logistic
            self.calls.clear()
            self.assertEqual(self._fetch(orders[:1]), shipment)
            self.assertEqual(sale.meli_shipment_logistic_type, logistic)
            self.assertEqual(sale.partner_shipping_id, delivery)
            self.assertLessEqual(len(sale.order_line.filtered('is_delivery')), 1)
            if logistic == 'fulfillment':
                self.assertNotIn('sla', self.calls)
        self.assertEqual(len(self.partner.child_ids.filtered(lambda p: p.type == 'delivery')), 1)

    def test_failed_costs_keep_money_but_update_tracking(self):
        orders, shipment, sale = self._import()
        shipment.write({'shipping_cost': 71, 'shipping_list_cost': 81, 'shipping_receiver_cost': 91})
        sale.meli_shipping_cost = 71
        picking = self._picking(sale)
        before = [(l.id, l.price_unit, l.product_uom_qty) for l in sale.order_line]
        for failed in ((503, {}), (200, {}), (200, {'receiver': {'cost': None}})):
            self.routes['costs'] = failed
            self.routes['']['tracking_number'] = 'LATE-TRACK'
            result = self._fetch(orders[:1])
            self.assertTrue(result['shipment_pending'])
            self.assertEqual(picking.carrier_tracking_ref, 'LATE-TRACK')
            self.assertEqual((shipment.shipping_cost, shipment.shipping_list_cost, shipment.shipping_receiver_cost), (71, 81, 91))
            self.assertEqual(sale.meli_shipping_cost, 71)
            self.assertEqual([(l.id, l.price_unit, l.product_uom_qty) for l in sale.order_line], before)

    def test_new_shipment_missing_cost_does_not_create_sale(self):
        orders = self._orders()
        self.routes['costs'] = (503, {})
        self.assertTrue(self._fetch(orders[:1])['shipment_pending'])
        shipment = self.Model.search([('shipping_id', '=', '900000001')])
        self.assertTrue(shipment)
        self.assertFalse(shipment.sale_order)
        self.assertEqual(shipment.tracking_number, 'TRACK-TEST-001')

    def test_failed_collection_keeps_amount_and_confirmed_zero_applies(self):
        orders, shipment, sale = self._import()
        shipment.shipping_receiver_cost = 91
        self.routes['costs'] = {'receiver': {'cost': 20}}
        with patch('odoo.addons.meli_oerp.models.shipment.requests.get', return_value=Mock(status_code=503)):
            self.assertTrue(self._fetch(orders[:1])['shipment_pending'])
        self.assertEqual(shipment.shipping_receiver_cost, 91)
        self.routes['costs'] = {'receiver': {'cost': 0}}
        self.assertEqual(self._fetch(orders[:1]), shipment)
        self.assertEqual(shipment.shipping_receiver_cost, 0)

    def test_locked_sale_tracking_without_contact_or_line_changes(self):
        orders, shipment, sale = self._import()
        picking = self._picking(sale)
        delivery = sale.partner_shipping_id
        street = delivery.street
        sale.locked = True
        before = [(l.id, l.price_unit, l.product_uom_qty) for l in sale.order_line]
        self.routes['']['tracking_number'] = 'LOCKED-TRACK'
        self.routes['']['destination']['shipping_address']['address_line'] = 'Different address 456'
        self._fetch(orders[:1])
        self.assertEqual(picking.carrier_tracking_ref, 'LOCKED-TRACK')
        self.assertEqual(sale.partner_shipping_id, delivery)
        self.assertEqual(delivery.street, street)
        self.assertEqual([(l.id, l.price_unit, l.product_uom_qty) for l in sale.order_line], before)

    def test_hidden_address_then_available_no_empty_contact(self):
        full = deepcopy(self.routes['']['destination']['shipping_address'])
        self.routes['']['destination']['shipping_address'] = None
        orders, shipment, sale = self._import()
        self.assertFalse(self.partner.child_ids.filtered(lambda p: p.type == 'delivery'))
        self.assertIsNone(self.env['mercadolibre.orders']._meli_receiver_from_shipment(shipment))
        self.routes['']['destination']['shipping_address'] = full
        self._fetch(orders[:1])
        delivery = sale.partner_shipping_id
        self.assertEqual(delivery.type, 'delivery')
        self.routes['']['destination']['shipping_address'] = None
        self._fetch(orders[:1])
        self.assertEqual(sale.partner_shipping_id, delivery)
        self.assertEqual(delivery.street, full['address_line'])

    def test_partial_address_enriched_without_duplicates(self):
        full = deepcopy(self.routes['']['destination']['shipping_address'])
        self.routes['']['destination']['shipping_address'] = {'address_line': full['address_line']}
        orders, shipment, sale = self._import()
        delivery = sale.partner_shipping_id
        self.assertFalse(delivery.zip)
        self.routes['']['destination']['shipping_address'] = full
        self._fetch(orders[:1])
        self.assertEqual(delivery.zip, '5000')
        self.assertEqual(delivery.country_id, self.env.ref('base.ar'))
        self.assertEqual(delivery.state_id.code, 'X')
        self.routes['']['destination']['shipping_address'] = {'address_line': 'New synthetic street 42'}
        self._fetch(orders[:1])
        self.assertEqual(sale.partner_shipping_id, delivery)
        self.assertEqual(delivery.street, 'New synthetic street 42')
        self.assertEqual(delivery.zip, '5000')
        self.assertEqual(len(self.partner.child_ids.filtered(lambda p: p.type == 'delivery')), 1)

    def test_manual_delivery_edit_and_forbidden_contact_preserved(self):
        orders, shipment, sale = self._import()
        delivery = sale.partner_shipping_id
        delivery.street = 'Manually edited street'
        self.routes['']['destination']['shipping_address']['address_line'] = 'Remote street 99'
        self._fetch(orders[:1])
        self.assertEqual(delivery.street, 'Manually edited street')
        delivery._meli_address_mark_synced()
        delivery.meli_update_forbidden = True
        self._fetch(orders[:1])
        self.assertEqual(delivery.street, 'Manually edited street')
        self.assertEqual(sale.partner_shipping_id, delivery)

    def test_history_failure_preserves_dates_and_operational_data(self):
        orders, shipment, sale = self._import()
        shipment.date_delivered = '2026-11-20 10:00:00'
        self.routes['history'] = (503, {})
        self.routes['']['tracking_number'] = 'HISTORY-UNAVAILABLE'
        picking = self._picking(sale)
        self._fetch(orders[:1])
        self.assertEqual(str(shipment.date_delivered), '2026-11-20 10:00:00')
        self.assertEqual(picking.carrier_tracking_ref, 'HISTORY-UNAVAILABLE')

    def test_resync_write_updates_tracking_without_carrier_method(self):
        orders, shipment, sale = self._import()
        picking = self._picking(sale)
        self.routes['']['tracking_number'] = 'RESYNC-TRACK'
        self.routes['']['tracking_method'] = None
        vals = shipment._meli_resync_status_vals(self.client)
        shipment.with_context(meli_shipment_operational=True).write(vals)
        self.assertEqual(picking.carrier_tracking_ref, 'RESYNC-TRACK')
        self.routes['']['tracking_number'] = None
        shipment.with_context(meli_shipment_operational=True).write(shipment._meli_resync_status_vals(self.client))
        self.assertEqual(picking.carrier_tracking_ref, 'RESYNC-TRACK')

    def test_unknown_logistics_do_not_update_picking(self):
        orders, shipment, sale = self._import()
        picking = self._picking(sale)
        picking.carrier_tracking_ref = 'PREVIOUS'
        self.routes['']['logistic']['type'] = 'unknown_synthetic'
        self.routes['']['tracking_number'] = 'UNTRUSTED'
        self.assertTrue(self._fetch(orders[:1])['shipment_pending'])
        self.assertEqual(picking.carrier_tracking_ref, 'PREVIOUS')

    def test_cross_company_contact_rejected(self):
        other = self.env['res.company'].create({'name': 'Synthetic other S03'})
        partner = self.env['res.partner'].create({'name': 'Other buyer', 'company_id': other.id})
        receiver = self.Model._meli_shipment_receiver(self.client, '900000001', seller_id='900000002')
        self.assertIsNone(self.Model.partner_delivery_id(partner, receiver, self.company))
        self.assertFalse(partner.child_ids)

    def test_positive_shipping_cost_creates_one_delivery_line(self):
        self.routes['']['lead_time'].update(cost=20, list_cost=30)
        self.routes['costs'] = {'receiver': {'user_id': 900000003, 'cost': 20},
                               'senders': [{'user_id': 900000099, 'cost': 999},
                                           {'user_id': 900000002, 'cost': 30}]}
        mp = Mock(status_code=200)
        mp.json.return_value = {'results': [{'status': 'approved', 'description': 'marketplace_shipment',
            'external_reference': '900000001', 'collector_id': 900000002, 'transaction_amount': 20}]}
        with patch('odoo.addons.meli_oerp.models.shipment.requests.get', return_value=mp):
            orders, shipment, sale = self._import()
            self._fetch(orders[:1])
        lines = sale.order_line.filtered('is_delivery')
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines.price_unit, 20)
        self.assertEqual(shipment.shipping_receiver_cost, 20)
        self.assertEqual(shipment.shipping_list_cost, 30)
        self.assertEqual(shipment.shipping_seller_cost, 0, 'sender.cost is not the payment charge')
        self.assertEqual(len(sale.order_line.filtered(lambda line: not line.is_delivery)), 2)

    def test_refresh_consumer_passes_operational_context(self):
        orders, shipment, sale = self._import()
        picking = self._picking(sale)
        self.routes['']['tracking_number'] = 'REFRESH-CONSUMER'
        vals = shipment._meli_resync_status_vals(self.client)
        # Keep the real refresh SQL and writes in TransactionCase's rollback-only cursor.
        # This verifies the consumer, not independent-cursor/concurrency behavior.
        with patch.object(self.env.registry, 'cursor', return_value=nullcontext(self.env.cr)):
            self.assertEqual(orders._meli_apply_shipment_refresh({shipment.id: vals}), 1)
        picking.invalidate_recordset()
        self.assertEqual(picking.carrier_tracking_ref, 'REFRESH-CONSUMER')

    def test_regular_partner_creation_keeps_odoo_address_propagation(self):
        parent = self.env['res.partner'].create({'name': 'Regular parent'})
        self.env['res.partner'].create({'name': 'Regular child', 'parent_id': parent.id,
                                        'type': 'delivery', 'street': 'Regular street 1'})
        self.assertEqual(parent.street, 'Regular street 1')

    def test_meli_delivery_preserves_parent_commercial_fields(self):
        self.partner.company_registry = 'SYNTHETIC-REGISTRY'
        self.partner.street = 'Fiscal street 5'
        orders, shipment, sale = self._import()
        delivery = sale.partner_shipping_id
        self.assertEqual(delivery.commercial_partner_id, self.partner)
        self.assertEqual(delivery.company_registry, 'SYNTHETIC-REGISTRY')
        self.assertEqual(self.partner.street, 'Fiscal street 5')

    def test_cancelled_picking_tracking_preserved(self):
        orders, shipment, sale = self._import()
        picking = self._picking(sale)
        picking.write({'carrier_tracking_ref': 'BEFORE-CANCEL', 'state': 'cancel'})
        self.routes['']['tracking_number'] = 'AFTER-CANCEL'
        self._fetch(orders[:1])
        self.assertEqual(picking.carrier_tracking_ref, 'BEFORE-CANCEL')


# Inherit only the synthetic fixture / HTTP transport, not the S02 mocked-business tests.
for _name in TestAcodeShipmentS02.__dict__:
    if _name.startswith('test_') and _name not in TestAcodeShipmentS03.__dict__:
        setattr(TestAcodeShipmentS03, _name, None)
