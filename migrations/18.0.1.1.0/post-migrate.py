from odoo import api, SUPERUSER_ID
from odoo.osv import expression


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for name in ('rule_hide_logistics_website_groups', 'rule_hide_logistics_website_dashboards'):
        rule = env.ref(f'missrose_analitica_modulo.{name}', raise_if_not_found=False)
        if rule:
            rule.unlink()

    companies = env['res.company']
    domain = expression.OR([
        companies._miss_rose_customer_domain(companies._miss_rose_company()),
        [('mr_last_purchase_date', '!=', False)],
        [('mr_purchase_count', '>', 0)],
    ])
    partners = env['res.partner'].with_context(active_test=False)
    last_id = 0
    while batch := partners.search(domain + [('id', '>', last_id)], order='id', limit=1000):
        batch._compute_mr_purchase_stats()
        batch.flush_recordset()
        last_id = batch[-1].id
