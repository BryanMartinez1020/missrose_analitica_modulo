from odoo import fields, models, tools
from odoo.tools import SQL

from .company_scope import COMPANY_NAME


class MissRoseKPI(models.Model):
    _name = "miss.rose.kpi"
    _description = "Indicadores Principales de Miss Rose"
    _auto = False

    name = fields.Char("Etiqueta", readonly=True)
    total_sales = fields.Monetary("Ingreso Total ($)", readonly=True)
    total_orders = fields.Integer("Facturas / Pedidos", readonly=True)
    total_customers = fields.Integer("Clientes", readonly=True)
    average_ticket = fields.Monetary("Gasto Promedio ($)", readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    currency_id = fields.Many2one('res.currency', string='Moneda', readonly=True)

    forecast_conservative = fields.Monetary("Pronóstico Conservador ($)", readonly=True)
    forecast_expected = fields.Monetary("Pronóstico Esperado ($)", readonly=True)
    forecast_optimistic = fields.Monetary("Pronóstico Optimista ($)", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)

        relation = self.env['res.partner']._fields['category_id'].relation
        self.env.cr.execute(SQL(
            '''
            CREATE VIEW miss_rose_kpi AS
            WITH company AS (
                SELECT id, currency_id
                FROM res_company
                WHERE name ILIKE %s
            )
            SELECT
                1 AS id,
                company.id AS company_id,
                company.currency_id,
                'Miss Rose Analytics' AS name,
                sales.total_sales,
                sales.total_orders,
                sales.total_customers,
                COALESCE(sales.total_sales / NULLIF(sales.total_orders, 0), 0) AS average_ticket,
                forecast.forecast_conservative,
                forecast.forecast_expected,
                forecast.forecast_optimistic
            FROM company
            CROSS JOIN LATERAL (
                SELECT COALESCE(SUM(amount_untaxed_signed), 0) AS total_sales,
                       COUNT(*) FILTER (WHERE move_type = 'out_invoice') AS total_orders,
                       COUNT(DISTINCT partner_id) FILTER (WHERE move_type = 'out_invoice') AS total_customers
                FROM account_move
                WHERE company_id = company.id AND state = 'posted'
                  AND move_type IN ('out_invoice', 'out_refund')
            ) sales
            CROSS JOIN LATERAL (
                SELECT COALESCE(SUM(p.mr_forecast_conservative), 0) AS forecast_conservative,
                       COALESCE(SUM(p.mr_forecast_expected), 0) AS forecast_expected,
                       COALESCE(SUM(p.mr_forecast_optimistic), 0) AS forecast_optimistic
                FROM res_partner p
                WHERE (p.company_id IS NULL OR p.company_id = company.id)
                  AND EXISTS (
                      SELECT 1 FROM %s tags
                      JOIN res_partner_category category ON category.id = tags.category_id
                      WHERE tags.partner_id = p.id AND category.name::text ILIKE %s
                  )
            ) forecast
            WHERE (SELECT COUNT(*) FROM company) = 1
            ''', COMPANY_NAME, SQL.identifier(relation), '%MISS ROSE%',
        ))
