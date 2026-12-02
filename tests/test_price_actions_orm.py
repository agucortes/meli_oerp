"""Web button/controller contract, without a browser or real HTTP connections.

Reuses the synthetic NoSDK fixtures and runs actual call_button/call_kw plus
clean_action. These checks do not substitute for Owl rendering in a browser.
"""
import json
from unittest.mock import patch

from lxml import etree
import requests
from odoo.addons.web.controllers.dataset import DataSet
from odoo.addons.website.tools import MockRequest
from odoo.tests import tagged
from odoo.tests.common import HttpCase, new_test_user

from . import test_price_sync_orm as price_tests


@tagged('post_install', '-at_install', 'acode_price_actions')
class TestPriceActions(price_tests.TestPriceSync):
    # Odoo deliberately loads only methods declared on this class. The parent
    # suite is selected separately through acode_price, avoiding double counts.
    def _button(self, record, method, active=None):
        context = {'allowed_company_ids': [self.company.id]}
        if active is not None:
            context.update(active_model=active._name, active_ids=active.ids, active_id=active[:1].id)
        with patch.object(HttpCase, 'http_port', return_value=0), \
                MockRequest(record.env, context=context), \
                patch.object(type(self.env['meli.util']), 'get_new_instance', return_value=self.client), \
                patch.object(self.client, 'need_login', return_value=False):
            action = DataSet().call_button(record._name, method, [record.ids], {'context': context})
        # JSON serialization must not leak PriceOperation, ORM records or tokens.
        serialized = json.dumps(action)
        self.assertNotIn('SYNTHETIC', serialized)
        self.assertEqual(json.loads(serialized), action)
        return action

    def _notice(self, action, kind, message):
        self.assertEqual(action['type'], 'ir.actions.client')
        self.assertEqual(action['tag'], 'display_notification')
        self.assertEqual(action['params']['type'], kind)
        self.assertEqual(action['params']['sticky'], kind != 'success')
        self.assertIn(message, action['params']['message'])
        self.assertEqual(action['params']['title'], 'Precios Mercado Libre')

    def test_price_button_success_notification(self):
        self._notice(self._button(self.product, 'product_post_price'), 'success', 'confirmados: 1')
        self.assertEqual(len(self.writes()), 1)

    def test_price_button_active_rule_visible_warning(self):
        self.rule('ACTIVE')
        self._notice(self._button(self.product, 'product_post_price'), 'warning', 'omitidos por automatización: 1')
        self.assertFalse(self.writes())

    def test_price_button_paused_rule_visible_warning(self):
        self.rule('PAUSED')
        self._notice(self._button(self.product, 'product_post_price'), 'warning', 'omitidos por regla pausada: 1')
        self.assertFalse(self.writes())

    def test_price_button_unknown_auth_does_not_report_success(self):
        self.overrides[('get', '/pricing-automation/items/MLA1/automation')] = (401, {'error': 'unauthorized'})
        self._notice(self._button(self.product, 'product_post_price'), 'warning', 'diferidos: 1')
        self.assertFalse(self.writes())

    def test_price_button_200_warning_does_not_report_success(self):
        self.overrides[('put', '/items/MLA1')] = (200, {'warnings': [{'code': 'item.price.not_modifiable'}]})
        self._notice(self._button(self.product, 'product_post_price'), 'warning', 'rechazados o ignorados por Mercado Libre: 1')

    def test_price_button_timeout_visible_pending(self):
        self.overrides[('put', '/items/MLA1')] = requests.Timeout('synthetic')
        self._notice(self._button(self.product, 'product_post_price'), 'warning', 'pendientes de verificar: 1')
        self.assertEqual(len(self.writes()), 1)

    def test_variant_wizard_price_only_controller(self):
        self.rule('ACTIVE')
        wizard = self.env['mercadolibre.product.post'].create({'post_price': True})
        self._notice(self._button(wizard, 'product_post', self.product), 'warning', 'omitidos por automatización: 1')
        self.assertFalse(self.writes())

    def test_template_wizard_price_only_controller(self):
        wizard = self.env['mercadolibre.product.template.post'].create({'post_price': True})
        self._notice(self._button(wizard, 'product_template_post', self.product.product_tmpl_id), 'success', 'confirmados: 1')
        self.assertEqual(len(self.writes()), 1)

    def _full_wizard(self, model, method, active):
        from ..models import product as product_module
        self.rule('ACTIVE')
        self.product.write({'meli_title': 'Synthetic price publication', 'meli_imagen_id': 'SYNTHETIC-IMAGE'})
        self.product.product_tmpl_id.meli_title = 'Synthetic price publication'
        wizard = self.env[model].create({})
        with patch.object(product_module, 'get_first_image_to_publish', return_value=b'synthetic'), \
                patch.object(type(self.product), 'product_meli_upload_image', return_value={'status': 'ok'}):
            action = self._button(wizard, method, active)
        self._notice(action, 'warning', 'omitidos por automatización: 1')
        bodies = [body for verb, path, body in self.writes() if path == '/items/MLA1']
        self.assertTrue(bodies)
        self.assertTrue(all('price' not in body for body in bodies))

    def test_variant_full_wizard_propagates_price_warning(self):
        self._full_wizard('mercadolibre.product.post', 'product_post', self.product)

    def test_template_full_wizard_propagates_price_warning(self):
        self._full_wizard('mercadolibre.product.template.post', 'product_template_post', self.product.product_tmpl_id)

    def test_wizard_views_and_actions_resolve_real_buttons(self):
        for name, model, button in (
                ('product_post', 'mercadolibre.product.post', 'product_post'),
                ('product_template_post', 'mercadolibre.product.template.post', 'product_template_post')):
            action = self.env.ref('meli_oerp.action_' + name)
            self.assertEqual(action.res_model, model)
            self.assertEqual(action.target, 'new')
            view = self.env.ref('meli_oerp.view_' + name)
            result = self.env[model].get_view(view_id=view.id, view_type='form')
            tree = etree.fromstring(result['arch'])
            self.assertTrue(tree.xpath("//field[@name='post_price']"))
            self.assertTrue(tree.xpath("//button[@type='object' and @name='%s']" % button))
        result = self.env['product.product'].get_view(view_type='form')
        tree = etree.fromstring(result['arch'])
        self.assertTrue(tree.xpath("//button[@name='product_post_price' and @type='object']"))

    def test_sales_manager_button_without_superuser_mode(self):
        user = new_test_user(self.env, login='synthetic-price-manager',
                            groups='base.group_user,sales_team.group_sale_manager',
                            company_id=self.company.id, company_ids=[(6, 0, self.company.ids)])
        record = self.product.with_user(user)
        self.assertFalse(record.env.su)
        self.rule('ACTIVE')
        self._notice(self._button(record, 'product_post_price'), 'warning', 'omitidos por automatización: 1')
        self.assertFalse(self.writes())

    def test_empty_wizard_selection_returns_notice(self):
        wizard = self.env['mercadolibre.product.post'].create({'post_price': True})
        self._notice(self._button(wizard, 'product_post'), 'warning', 'Sin precios para procesar.')
        self.assertFalse(self.calls)
