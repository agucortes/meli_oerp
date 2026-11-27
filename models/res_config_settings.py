from odoo import models, fields, api, SUPERUSER_ID
from logging import getLogger

_log = getLogger(__name__)

class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    mercadolibre_pricelist = fields.Many2one(
        'product.pricelist', string='Lista de precios de Mercado Libre',
        related='company_id.mercadolibre_pricelist', readonly=False,
        check_company=True,
    )
    mercadolibre_pricelist_usd = fields.Many2one(
        'product.pricelist', string='Lista de precios para publicaciones en USD',
        related='company_id.mercadolibre_pricelist_usd', readonly=False,
        check_company=True,
    )

    mercadolibre_client_id = fields.Char(
        string='Client Id', 
        help='Client ID', 
        related="company_id.mercadolibre_client_id",
        readonly=False
    )
    mercadolibre_secret_key = fields.Char(
        string='Secret key', 
        help='Secret key',
        related="company_id.mercadolibre_secret_key",
        readonly=False
    )
    mercadolibre_access_token = fields.Char(
        string='Access Token', 
        help='Access Token', 
        related="company_id.mercadolibre_access_token",
        readonly=False
    )
    mercadolibre_refresh_token = fields.Char(
        string='Refresh Token', 
        help='Refresh Token',
        related="company_id.mercadolibre_refresh_token",
        readonly=False
    )
    meli_api_url = fields.Char(
        string='URL de la API de Mercado Libre',
        related='company_id.meli_api_url',
        readonly=False,
    )
