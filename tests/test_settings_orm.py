"""Settings installation regression, synthetic credentials in a disposable DB."""
from lxml import etree
from odoo.tests import TransactionCase, tagged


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
