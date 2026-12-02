"""S04: remote order -> real sale/stock/invoice consumers, synthetic transport only."""
from copy import deepcopy
import json
from unittest.mock import patch

import requests
from lxml import html as html_parser
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import tagged
from . import test_s03_shipment_orm as s03
from .test_k03_direcciones_manuales import _order_json, _MPNoDisponible


@tagged('post_install', '-at_install', '-acode_s02', '-acode_s03', 'acode_s04')
class TestAcodeShipmentFlow(s03.TestAcodeShipmentS03, AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Accounting common uses a regular test user; give that synthetic user
        # the connector's existing role instead of bypassing access with sudo.
        cls.env.user.write({'groups_id': [(4, cls.env.ref('meli_oerp.group_mercadolibre_manager').id),
                                          (4, cls.env.ref('stock.group_stock_user').id)]})

    def _remote_order(self, logistic='drop_off'):
        oj = _order_json()
        oj.update(id=900000010, seller={'id': 900000002}, shipping={'id': 900000001},
                  currency_id=self.company.currency_id.name)
        oj['buyer']['id'] = 900000003
        oj['order_items'][0]['item']['id'] = 'MLA900000030'
        oj['order_items'][0]['currency_id'] = self.company.currency_id.name
        for payment in oj['payments']:
            payment['currency_id'] = self.company.currency_id.name
        self.product.write({'meli_id': 'MLA900000030', 'type': 'consu', 'is_storable': True,
                            'invoice_policy': 'order',
                            'default_code': oj['order_items'][0]['item']['seller_sku']})
        self.routes['orders'] = self.routes['orders'][:1]
        self.routes['orders'][0]['pack_id'] = None
        self.routes['']['logistic']['type'] = logistic
        self._items()
        base_get = self._get
        self.remote_orders = {'900000010': oj}

        def get(url, **kwargs):
            if '/shipments/' in url:
                return base_get(url, **kwargs)
            path = url.removeprefix('https://example.invalid/proxy').removesuffix('?include_attributes=all')
            routes = {'/sites': [{'id': 'MLA', 'name': 'Argentina'}],
                      '/items/MLA900000030': {'id': 'MLA900000030', 'title': 'Synthetic Item'}}
            for oid, order in self.remote_orders.items():
                routes.update({f'/orders/{oid}': order, f'/orders/{oid}/billing_info': {},
                               f'/orders/{oid}/discounts': {}})
            self.assertIn(path, routes)
            response = requests.Response()
            response.status_code = 200
            response._content = json.dumps(routes[path]).encode()
            response.url = url
            return response
        self.session.get.side_effect = get
        return oj

    def _import_remote(self, oj):
        with patch('odoo.addons.meli_oerp.models.orders.requests.get', return_value=_MPNoDisponible()):
            result = self.env['mercadolibre.orders'].orders_update_order_json(
                {'id': False, 'order_json': deepcopy(oj)}, meli=self.client, config=self.company)
        self.assertFalse(isinstance(result, dict) and result.get('error'), result)
        return self.Model.search([('shipping_id', '=', '900000001'), ('company_id', '=', self.company.id)])

    def _flow(self, logistic):
        oj = self._remote_order(logistic)
        shipment = self._import_remote(oj)
        self.assertEqual(len(shipment), 1)
        sale = shipment.sale_order
        self.assertTrue(sale)
        self.assertEqual(sale.meli_shipment_logistic_type, logistic)
        self.assertEqual(sale.partner_shipping_id.street, 'Calle de Prueba 123')
        self.assertEqual(self.calls.count(''), 1, 'Early read and fetch share the same snapshot')
        sale.action_confirm()
        picking = sale.picking_ids.filtered(lambda p: p.picking_type_code == 'outgoing')
        self.assertTrue(picking)
        invoice = sale._create_invoices()
        invoice.action_post()
        self.assertEqual(invoice.state, 'posted')
        amount = invoice.amount_total
        invoice_lines = [(l.id, l.price_unit, l.quantity, l.balance) for l in invoice.invoice_line_ids]
        sale.locked = True
        shipping_partner = sale.partner_shipping_id
        shipping_partner.street = 'Protected manual delivery 42'
        before = (sale.order_line.ids, shipment.shipment_items.ids, self.partner.child_ids.ids)
        self.routes['']['tracking_number'] = 'AFTER-INVOICE-TRACK'
        self.routes['']['status'] = 'shipped'
        self.assertEqual(self._import_remote(oj), shipment)
        self.assertEqual((sale.order_line.ids, shipment.shipment_items.ids, self.partner.child_ids.ids), before)
        self.assertEqual(shipping_partner.street, 'Protected manual delivery 42')
        self.assertEqual(set(picking.mapped('carrier_tracking_ref')), {'AFTER-INVOICE-TRACK'})
        self.assertEqual(invoice.amount_total, amount)
        self.assertEqual([(l.id, l.price_unit, l.quantity, l.balance) for l in invoice.invoice_line_ids], invoice_lines)
        if logistic == 'fulfillment':
            self.assertFalse(shipment.can_print_label()[0])
            self.assertNotIn('sla', self.calls)
        return shipment, sale, invoice

    def test_standard_order_to_invoice_and_late_tracking(self):
        self._flow('drop_off')

    def test_flex_order_to_invoice_and_late_tracking(self):
        self._flow('self_service')

    def test_full_order_to_invoice_and_no_label(self):
        self._flow('fulfillment')

    def test_invoice_shipment_report_html(self):
        shipment, sale, invoice = self._flow('drop_off')
        self.assertEqual(invoice._get_meli_shipment(), shipment)
        values = invoice._get_shipment()
        self.assertEqual(values['shipping_id'], shipment.shipping_id)
        self.assertTrue(values['items'])
        html, _ = self.env['ir.actions.report']._render_qweb_html(
            'meli_oerp.report_invoice_shipment_view', invoice.ids)
        self.assertIn(b'Calle de Prueba 123', html if isinstance(html, bytes) else html.encode())
        self.assertFalse(html_parser.fromstring(html).xpath('//img[@title="900000001"]'))
        # Synthetic one-pixel PNG; exercise the image branch, not only its absence.
        shipment.write({'pdfimage_filename': 'synthetic.png', 'pdfimage_file':
            b'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII='})
        html, _ = self.env['ir.actions.report']._render_qweb_html(
            'meli_oerp.report_invoice_shipment_view', invoice.ids)
        images = html_parser.fromstring(html).xpath('//img[@title="900000001"]')
        self.assertEqual(len(images), 1)
        self.assertTrue(images[0].get('src').startswith('data:image/png;base64,'))

    def test_invoice_without_shipment_has_empty_report_contract(self):
        invoice = self.env['account.move'].create({'move_type': 'out_invoice', 'partner_id': self.partner.id})
        self.assertFalse(invoice._get_meli_shipment())
        self.assertEqual(invoice._get_shipment()['items'], [])

    def test_report_ambiguous_origin_does_not_select_arbitrary_sale(self):
        orders, shipment, sale = self._import()
        other = self.env['sale.order'].create({'name': sale.name, 'partner_id': self.partner.id})
        self.assertNotEqual(other, sale)
        invoice = self.env['account.move'].create({'move_type': 'out_invoice', 'partner_id': self.partner.id,
                                                  'invoice_origin': sale.name})
        self.assertFalse(invoice._get_meli_shipment())

    def test_invoice_origin_fallback_is_scoped_to_company(self):
        orders, shipment, sale = self._import()
        invoice = self.env['account.move'].create({'move_type': 'out_invoice', 'partner_id': self.partner.id,
                                                  'invoice_origin': sale.name})
        self.assertEqual(invoice._get_meli_shipment(), shipment)
        other_company = self.env['res.company'].create({'name': 'S04 other company'})
        # The name is real, but the invoice belongs to another company.
        other_invoice = self.env['account.move'].sudo().new({
            'company_id': other_company.id, 'move_type': 'out_invoice', 'invoice_origin': sale.name})
        self.assertFalse(other_invoice._get_meli_shipment())

    def _pack_flow(self, tagged_pack=False):
        refs = deepcopy(self.routes['orders'])
        first = self._remote_order()
        first['pack_id'] = int(refs[0]['pack_id'])
        if tagged_pack:
            first['tags'].append('pack_order')
        second = deepcopy(first)
        second['id'] = int(refs[1]['order_id'])
        second['order_items'][0]['quantity'] = 2
        second.update(total_amount=2000, paid_amount=2000)
        second['payments'][0].update(id=99513002, transaction_amount=2000, total_paid_amount=2000)
        self.remote_orders[str(second['id'])] = second
        refs[1].update(item_id=refs[0]['item_id'], variation_id=None)
        self.routes['orders'] = refs
        self._items()
        with patch('odoo.addons.meli_oerp.models.orders.requests.get', return_value=_MPNoDisponible()):
            result = self.env['mercadolibre.orders'].orders_update_order_json(
                {'id': False, 'order_json': deepcopy(first)}, meli=self.client, config=self.company)
        self.assertTrue(result.get('shipment_pending'), result)
        order_ids = [str(first['id']), str(second['id'])]
        self.assertFalse(self.env['sale.order'].search([('meli_order_id', 'in', order_ids + [','.join(order_ids)])]))
        shipment = self._import_remote(second)
        self.assertEqual(set(shipment.orders.mapped('order_id')), set(order_ids))
        sale = shipment.sale_order
        self.assertTrue(sale)
        self.assertEqual(sorted(sale.order_line.filtered(lambda l: not l.is_delivery).mapped('product_uom_qty')), [1, 2])
        before = (sale.order_line.ids, shipment.shipment_items.ids)
        self._import_remote(first)
        self._import_remote(second)
        self.assertEqual((sale.order_line.ids, shipment.shipment_items.ids), before)
        self.assertEqual(len(self.env['sale.order'].search([('meli_order_id', '=', ','.join(order_ids))])), 1)

    def test_pack_import_waits_for_both_orders_then_is_idempotent(self):
        self._pack_flow()

    def test_pack_tag_retains_original_behavior(self):
        self._pack_flow(tagged_pack=True)


# Reuse setup/transport helpers, not the parent's tests or their class-level tags.
for _parent in (s03.TestAcodeShipmentS03, s03.TestAcodeShipmentS03.__bases__[0]):
    for _name in _parent.__dict__:
        if _name.startswith('test_') and _name not in TestAcodeShipmentFlow.__dict__:
            setattr(TestAcodeShipmentFlow, _name, None)
