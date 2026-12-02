from ast import literal_eval
from lxml import etree

from odoo import _, api, models
from odoo.exceptions import AccessError
from odoo.http import request
from odoo.osv import expression


MODULE = 'missrose_analitica_modulo'
GROUP = f'{MODULE}.group_miss_rose_user'
COMPANY_NAME = 'Miss Rose'
CUSTOMER_DOMAIN = [('category_id.name', 'ilike', 'MISS ROSE')]


class ResCompany(models.Model):
    _inherit = 'res.company'

    @api.model
    def _miss_rose_company(self):
        companies = self.sudo().search([('name', '=ilike', COMPANY_NAME)], limit=2)
        return companies if len(companies) == 1 else companies.browse()

    @api.model
    def _miss_rose_is_active(self):
        company = self._miss_rose_company()
        user = self.env.user
        allowed_ids = user.company_ids.ids
        if not company or company.id not in allowed_ids or not user.has_group(GROUP):
            return False

        company_ids = self.env.context.get('allowed_company_ids')
        if company_ids is None and request:
            # HTTP menu and report routes may run without the web client's ORM context.
            cookie = request.httprequest.cookies.get('cids', '').replace(',', '-')
            if cookie and all(part.isdecimal() for part in cookie.split('-')):
                cookie_ids = [int(part) for part in cookie.split('-')]
                if set(cookie_ids).issubset(allowed_ids):
                    company_ids = cookie_ids
        if company_ids and not set(company_ids).issubset(allowed_ids):
            return False
        return (company_ids[0] if company_ids else user.company_id.id) == company.id

    @api.model
    def _check_miss_rose_company(self):
        if not self._miss_rose_is_active():
            raise AccessError(_('Selecciona Miss Rose como compañía principal y verifica tu permiso de Miss Rose Analítica.'))
        return self._miss_rose_company()

    @api.model
    def _miss_rose_customer_domain(self, company):
        if not company:
            return [('id', '=', False)]
        return CUSTOMER_DOMAIN + [('company_id', 'in', [False, company.id])]


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    def load_menus(self, debug):
        menus = super().load_menus(debug)
        root = self.env.ref(f'{MODULE}.missrose_analitica_modulo_menu_root', raise_if_not_found=False)
        if not root or root.id not in menus or self.env['res.company']._miss_rose_is_active():
            return menus

        # Filter after Odoo's cached lookup so the result follows the current company.
        visible_menus = {
            menu_id: menu for menu_id, menu in menus.items()
            if menu.get('app_id') != root.id and menu_id != root.id
        }
        visible_menus['root'] = dict(
            menus['root'], children=[menu_id for menu_id in menus['root']['children'] if menu_id != root.id],
        )
        return visible_menus


class IrActionsActWindow(models.Model):
    _inherit = 'ir.actions.act_window'

    def _get_action_dict(self):
        result = super()._get_action_dict()
        xmlid = self.get_external_id().get(self.id, '')
        if not xmlid.startswith(f'{MODULE}.'):
            return result

        companies = self.env['res.company']
        company = companies._check_miss_rose_company()
        context = literal_eval(result['context'] or '{}')
        context['allowed_company_ids'] = company.ids
        if result['res_model'] == 'product.template':
            context['default_company_id'] = company.id
        result['context'] = repr(context)
        model = result['res_model']
        if model == 'res.partner':
            form = self.env.ref(f'{MODULE}.view_partner_form_inherit_miss_rose')
            result['views'] = [(form.id if kind == 'form' else view_id, kind) for view_id, kind in result['views']]
            scope = companies._miss_rose_customer_domain(company)
        elif model in ('account.move', 'pos.order', 'sale.order', 'product.template'):
            scope = [('company_id', '=', company.id)]
        else:
            return result
        if xmlid == f'{MODULE}.action_miss_rose_quotations':
            # The company is the sole criterion for this action, including on databases with the old domain.
            result['domain'] = repr(scope)
        else:
            result['domain'] = repr(expression.AND([literal_eval(result['domain'] or '[]'), scope]))
        return result


class IrFilters(models.Model):
    _inherit = 'ir.filters'

    @api.model
    def _get_action_domain(self, action_id=None, embedded_action_id=None, embedded_parent_res_id=None):
        domain = super()._get_action_domain(action_id, embedded_action_id, embedded_parent_res_id)
        if action_id:
            tickets_action = self.env.ref(f'{MODULE}.action_miss_rose_pos_tickets', raise_if_not_found=False)
            if tickets_action and action_id == tickets_action.id:
                # Saving a ticket favorite must only match other favorites for this action.
                domain = expression.AND([domain, [('action_id', '=', action_id)]])
        return domain


class IrActionsClient(models.Model):
    _inherit = 'ir.actions.client'

    def read(self, fields=None, load='_classic_read'):
        actions = super().read(fields, load)
        if fields is not None and 'context' not in fields:
            return actions

        dashboard = self.env.ref(f'{MODULE}.action_miss_rose_spreadsheet_dashboard', raise_if_not_found=False)
        if dashboard and dashboard.id in self.ids:
            company = self.env['res.company']._check_miss_rose_company()
            for action in actions:
                if action['id'] == dashboard.id:
                    context = literal_eval(action['context'] or '{}')
                    context['miss_rose_company_id'] = company.id
                    action['context'] = repr(context)
        return actions


class IrActions(models.Model):
    _inherit = 'ir.actions.actions'

    def get_bindings(self, model_name):
        bindings = super().get_bindings(model_name)
        if model_name == 'res.partner' and bindings.get('report') and not self.env['res.company']._miss_rose_is_active():
            report_ids = {
                self.env['ir.model.data']._xmlid_to_res_id(f'{MODULE}.{name}', raise_if_not_found=False)
                for name in ('action_report_miss_rose_customers', 'action_report_miss_rose_forecast')
            }
            bindings['report'] = [report for report in bindings['report'] if report['id'] not in report_ids]
        return bindings


class IrActionsReport(models.Model):
    _inherit = 'ir.actions.report'

    def _get_rendering_context(self, report, docids, data):
        if not report.report_name.startswith(f'{MODULE}.'):
            return super()._get_rendering_context(report, docids, data)

        company = self.env['res.company']._check_miss_rose_company()
        scoped = self.with_context(allowed_company_ids=company.ids)
        if report.model == 'res.partner':
            scoped.env['res.partner'].browse(docids)._check_miss_rose_customers()
        values = super(IrActionsReport, scoped)._get_rendering_context(report, docids, data)
        values['company'] = company
        return values


class Board(models.AbstractModel):
    _inherit = 'board.board'

    @api.model
    def get_view(self, view_id=None, view_type='form', **options):
        view = super().get_view(view_id, view_type, **options)
        dashboard = self.env.ref(f'{MODULE}.view_miss_rose_dashboard_board', raise_if_not_found=False)
        if not dashboard or view['id'] != dashboard.id:
            return view

        self.env['res.company']._check_miss_rose_company()
        arch = etree.fromstring(view['arch'])
        actions = {}
        for suffix in ('kpi', 'graph', 'pivot'):
            action = self.env.ref(f'{MODULE}.action_miss_rose_board_{suffix}')
            actions[action.id] = action.sudo()
        for node in arch.xpath('./board/column/action'):
            action = actions.get(int(node.get('name')))
            if not action or not self.env[action.res_model].has_access('read'):
                node.getparent().remove(node)
                continue
            values = action._get_action_dict()
            node.set('context', values['context'])
            node.set('domain', values['domain'] or '[]')
        view['arch'] = etree.tostring(arch, encoding='unicode')
        return view


class IrBinary(models.AbstractModel):
    _inherit = 'ir.binary'

    def _find_record_check_access(self, record, access_token, field):
        if record._name == 'miss.rose.stock.report':
            company = self.env['res.company']._check_miss_rose_company()
            record = record.with_context(allowed_company_ids=company.ids)
        return super()._find_record_check_access(record, access_token, field)
