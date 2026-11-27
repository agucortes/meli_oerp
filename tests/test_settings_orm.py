"""Settings installation regression, synthetic credentials in a disposable DB."""
from lxml import etree
from odoo.tests import TransactionCase, tagged
from odoo.tools import convert_file
from odoo.tools.safe_eval import safe_eval


@tagged('post_install', '-at_install', 'acode_settings')
class TestAcodeSettings(TransactionCase):
    def test_settings_persist_on_selected_company_only(self):
        first = self.env.company
        second = self.env['res.company'].create({'name': 'Synthetic Settings Company'})
        names = ('mercadolibre_client_id', 'mercadolibre_secret_key',
                 'mercadolibre_access_token', 'mercadolibre_refresh_token')
        initial = {name: first[name] for name in names}
        settings = self.env['res.config.settings'].create({'company_id': second.id})
        values = {name: 'SYNTHETIC-SETTINGS-' + name for name in names}
        settings.write(values)
        fresh = self.env['res.config.settings'].create({'company_id': second.id})
        for name in names:
            self.assertEqual(second[name], values[name])
            self.assertEqual(fresh[name], values[name])
            self.assertEqual(first[name], initial[name])
        settings.company_id = first
        for name in names:
            self.assertEqual(settings[name], initial[name])

    def test_settings_view_loads_and_masks_credentials(self):
        view = self.env.ref('meli_oerp.view_conf_settings_meli_form')
        result = self.env['res.config.settings'].get_view(view_id=view.id, view_type='form')
        arch = etree.fromstring(result['arch'])
        for name in ('mercadolibre_secret_key', 'mercadolibre_access_token', 'mercadolibre_refresh_token'):
            nodes = arch.xpath("//field[@name='%s']" % name)
            self.assertTrue(nodes, name)
            self.assertTrue(all(n.get('password', '').lower() in ('true', '1') for n in nodes))
        self.assertTrue(arch.xpath("//field[@name='mercadolibre_client_id']"))
        self.assertTrue(arch.xpath("//field[@name='meli_api_url']"))
        self.assertFalse(arch.xpath("//field[@name='mercadolibre_sending_message_to_customer']"))

    def test_pricelist_selected_in_settings_is_used_by_publisher(self):
        product = self.env['product.product'].create({
            'name': 'Synthetic configured price', 'list_price': 100, 'taxes_id': [(5, 0, 0)]})
        pricelist = self.env['product.pricelist'].create({
            'name': 'Synthetic Mercado Libre', 'company_id': self.env.company.id,
            'currency_id': self.env.company.currency_id.id,
            'item_ids': [(0, 0, {'applied_on': '0_product_variant', 'product_id': product.id,
                                'compute_price': 'fixed', 'fixed_price': 321.25})]})
        items = self.env['product.pricelist.item']
        before = items.search_count([])
        self.env['res.config.settings'].create({
            'company_id': self.env.company.id, 'mercadolibre_pricelist': pricelist.id})
        fresh = self.env['res.config.settings'].create({'company_id': self.env.company.id})
        self.assertEqual(fresh.mercadolibre_pricelist, pricelist)
        self.assertAlmostEqual(float(product.set_meli_price(config=self.env.company)), 321.25)
        self.assertEqual(items.search_count([]), before)

    def test_pricelist_settings_keep_companies_independent(self):
        first = self.env.company
        before = first.mercadolibre_pricelist
        second = self.env['res.company'].create({'name': 'Synthetic pricing company'})
        price = self.env['product.pricelist'].create({'name': 'Synthetic shared list'})
        settings = self.env['res.config.settings'].create({
            'company_id': second.id, 'mercadolibre_pricelist': price.id})
        self.assertEqual(second.mercadolibre_pricelist, price)
        self.assertEqual(first.mercadolibre_pricelist, before)
        settings.company_id = first
        self.assertEqual(settings.mercadolibre_pricelist, before)

    def test_navigation_is_app_and_preserves_existing_records(self):
        root = self.env.ref('meli_oerp.menu_meli')
        self.assertFalse(root.parent_id)
        self.assertTrue(root.web_icon_data)
        self.assertFalse(self.env.ref('meli_oerp.menu_meli_oerp_pricelist_items').active)
        self.assertTrue(self.env.ref('meli_oerp.action_meli_oerp_pricelist_items_tree').exists())
        self.assertEqual(self.env.ref('meli_oerp.menu_meli_postings').action.res_model, 'mercadolibre.posting')
        settings = self.env.ref('meli_oerp.menu_meli_settings')
        self.assertIn(self.env.ref('base.group_system'), settings.groups_id)
        self.assertEqual(safe_eval(settings.action.context)['module'], 'meli_oerp')
        result = self.env['res.config.settings'].get_view(
            view_id=self.env.ref('meli_oerp.view_conf_settings_meli_form').id, view_type='form')
        arch = etree.fromstring(result['arch'])
        app = arch.xpath("//app[@name='meli_oerp']")
        self.assertEqual(len(app), 1)
        self.assertTrue(app[0].xpath(".//field[@name='mercadolibre_pricelist']"))
        self.assertTrue(app[0].xpath(".//field[@name='mercadolibre_client_id']"))

    def test_orders_action_filters_existing_sales(self):
        partner = self.env['res.partner'].create({'name': 'Synthetic navigation buyer'})
        sale = self.env['sale.order'].create({'partner_id': partner.id, 'meli_order_id': 'SYNTHETIC-ML'})
        other = self.env['sale.order'].create({'partner_id': partner.id})
        action = self.env.ref('meli_oerp.action_meli_sales')
        records = self.env[action.res_model].search(safe_eval(action.domain) + [('id', 'in', (sale | other).ids)])
        self.assertEqual(records, sale)
        # Validate the relational delivery domain against the real ORM as well.
        action = self.env.ref('meli_oerp.action_meli_deliveries')
        self.env[action.res_model].search(safe_eval(action.domain), limit=1)

    def test_xml_update_moves_old_menu_without_duplicates(self):
        root = self.env.ref('meli_oerp.menu_meli')
        root.parent_id = self.env.ref('sale.sale_menu_root')
        prices = self.env.ref('meli_oerp.menu_meli_oerp_pricelist_items')
        prices.active = True
        original_id = root.id
        # ir.ui.menu filters visibility in _search even with active_test=False.
        # Inventory all records here, including the price menu we deliberately hide.
        menus = self.env['ir.ui.menu'].with_context(active_test=False, **{'ir.ui.menu.full_list': True})
        menu_ids = set(menus.search([]).ids)
        for path in ('views/posting_view.xml', 'views/meli_navigation.xml'):
            convert_file(self.env, 'meli_oerp', path, {}, mode='update')
        self.assertFalse(root.parent_id)
        self.assertEqual(root.id, original_id)
        self.assertFalse(prices.active)
        self.assertEqual(set(menus.search([]).ids), menu_ids)
