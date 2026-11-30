import base64
import re
from io import BytesIO
from math import floor

from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_is_zero, formatLang
from odoo.tools.misc import xlsxwriter


class MissRoseStockReport(models.TransientModel):
    _name = 'miss.rose.stock.report'
    _description = 'Reporte de existencias de Miss Rose'

    report_type = fields.Selection(
        [('all', 'Todos los productos'), ('presentations', 'Productos con presentaciones')],
        string='Productos', required=True, default='all',
    )
    file_type = fields.Selection(
        [('pdf', 'PDF'), ('xlsx', 'Excel')],
        string='Formato', required=True, default='xlsx',
    )
    export_file = fields.Binary(attachment=False, readonly=True)

    def _stock_report_data(self):
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group('missrose_analitica_modulo.group_miss_rose_user'):
            raise AccessError(_('No tienes acceso al reporte de existencias de Miss Rose.'))

        companies = self.env.user.company_ids.filtered(
            lambda company: ''.join(company.name.lower().split()) == 'missrose'
        )
        company = self.env.company if self.env.company in companies else companies
        if len(company) != 1:
            raise UserError(_('Selecciona una compañía Miss Rose a la que tengas acceso.'))

        category_prefix = re.compile(r'^miss\s*rose(?=\s|/|$)', re.IGNORECASE)
        categories = self.env['product.category'].search([
            ('complete_name', '=ilike', 'miss%rose%'),
        ], order='complete_name, id').filtered(
            lambda category: category_prefix.match(category.complete_name)
        )
        products = self.env['product.product'].with_context(
            {'allowed_company_ids': company.ids, 'lang': self.env.lang, 'display_default_code': False}
        ).search([
            ('is_storable', '=', True),
            ('categ_id', 'in', categories.ids),
            ('company_id', 'in', [False, company.id]),
        ], order='name, id')

        tiers_by_product = {}
        if self.report_type == 'presentations':
            if 'pos.product.presentation' not in self.env:
                raise UserError(_('El módulo de presentaciones POS debe estar instalado para este reporte.'))
            # Analytics users can read the presentation details for the eligible products.
            tiers = self.env['pos.product.presentation'].sudo().search([
                ('company_id', '=', company.id),
                ('product_id', 'in', products.ids),
                ('active', '=', True),
                ('quantity_units', '>', 0),
            ], order='quantity_units desc, sequence, id')
            tiers_by_product = tiers.grouped('product_id')
            products = products.filtered(lambda product: product in tiers_by_product)

        # Use the same on-hand calculation that Odoo displays on the product, scoped to Miss Rose.
        quantities = {
            row['id']: row['qty_available']
            for row in products.sudo().read(['qty_available'])
        }
        currency = company.currency_id
        sections = {}
        for product in products:
            quantity = quantities[product.id]
            if quantity < 0:
                continue
            section = sections.setdefault(product.categ_id.id, {
                'name': product.categ_id.complete_name, 'rows': [],
            })
            name = product.display_name
            if self.report_type == 'all':
                price = product.lst_price
                section['rows'].append((name, quantity, price, currency.round(quantity * price)))
                continue

            remaining = quantity
            total = 0
            unpriced_units = 0
            breakdown = []
            for tier in tiers_by_product[product]:
                count = floor(remaining / tier.quantity_units)
                if not count:
                    continue
                units = count * tier.quantity_units
                remaining -= units
                amount = currency.round(count * tier.final_price)
                total += amount
                if not tier.final_price:
                    unpriced_units += units
                presentation = f'{tier.name.strip().capitalize()} de {tier.quantity_units} u.'
                breakdown.append((presentation, count, tier.quantity_units,
                                  tier.final_price or None, amount if tier.final_price else None))

            if float_is_zero(remaining, precision_rounding=product.uom_id.rounding):
                remaining = 0
            loose_price = product.lst_price
            if remaining and loose_price:
                amount = currency.round(remaining * loose_price)
                total += amount
                breakdown.append((_('Unidades sueltas'), remaining, 1, loose_price, amount))
            if not breakdown:
                breakdown.append((_('Sin presentaciones completas'), None, None, None, None))
            section['rows'].append((
                name, quantity, breakdown, remaining, bool(remaining and not loose_price),
                currency.round(total), unpriced_units + (remaining if not loose_price else 0),
            ))

        sections = [sections[category.id] for category in categories if category.id in sections]
        rows = [row for section in sections for row in section['rows']]
        return {
            'company': company,
            'currency': currency,
            'title': dict(self._fields['report_type'].selection)[self.report_type],
            'sections': sections,
            'total': currency.round(sum(row[5] if self.report_type == 'presentations' else row[3] for row in rows)),
            'total_units': sum(row[1] for row in rows),
            'loose_units': sum(row[3] for row in rows) if self.report_type == 'presentations' else 0,
            'unpriced_units': sum(row[6] for row in rows) if self.report_type == 'presentations' else 0,
            'has_unpriced_leftovers': self.report_type == 'presentations' and any(row[4] for row in rows),
        }

    def _format_money(self, amount, currency):
        return formatLang(self.env, amount, digits=currency.decimal_places)

    def _format_quantity(self, amount):
        return formatLang(self.env, amount, digits=self.env['decimal.precision'].precision_get(
            'Product Unit of Measure'
        ))

    def action_download(self):
        self.ensure_one()
        if self.file_type == 'pdf':
            return self.env.ref(
                'missrose_analitica_modulo.action_report_miss_rose_stock'
            ).with_context(landscape=self.report_type == 'presentations').report_action(self, config=False)

        report = self._stock_report_data()
        currency = report['currency']
        output = BytesIO()
        with xlsxwriter.Workbook(output, {'in_memory': True, 'strings_to_formulas': False,
                                         'strings_to_urls': False}) as workbook:
            header = workbook.add_format({'bold': True, 'bg_color': '#E6EFF1'})
            digits = self.env['decimal.precision'].precision_get('Product Unit of Measure')
            number = workbook.add_format({'num_format': '#,##0' + ('.' + '0' * digits if digits else '')})
            decimals = '.' + ('0' * currency.decimal_places) if currency.decimal_places else ''
            money = workbook.add_format({'num_format': '#,##0' + decimals})
            title = workbook.add_format({'bold': True, 'font_size': 15})
            total_format = workbook.add_format({'bold': True, 'bg_color': '#E6EFF1',
                                                'num_format': '#,##0' + decimals})
            if self.report_type == 'presentations':
                self._write_presentations(workbook, report, number.num_format, money.num_format)
            else:
                stock = workbook.add_worksheet('Existencias')
                stock.set_column('A:A', 48)
                stock.set_column('B:B', 17, number)
                stock.set_column('C:D', 24, money)
                stock.merge_range(0, 0, 0, 3,
                                  f"{report['company'].name} · {report['title']} · {currency.name}", title)
                stock.write_row(2, 0, ['Nombre', 'Cantidad real', 'Precio de venta', 'Total saldo producto'], header)
                total_row = self._write_category_sections(stock, report['sections'], 'rows', 4, header)
                stock.write(total_row, 0, 'Total general', header)
                stock.write(total_row, 3, report['total'], total_format)
                stock.freeze_panes(3, 0)

        self.export_file = base64.b64encode(output.getvalue())
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{self._name}/{self.id}/export_file/Existencias_Miss_Rose_{self.report_type}.xlsx?download=true',
            'target': 'download',
        }

    def _write_presentations(self, workbook, report, quantity_format, money_format):
        sheet = workbook.add_worksheet('Existencias por presentación')
        navy = '#1E365D'
        title = workbook.add_format({'bold': True, 'font_size': 18, 'font_color': navy})
        note = workbook.add_format({'font_color': '#555555'})
        header = workbook.add_format({'bold': True, 'bg_color': navy, 'font_color': '#FFFFFF'})
        band = {'bold': True, 'bg_color': '#E8EEF6', 'font_color': navy}
        category = workbook.add_format(band)
        total_band = {'bold': True, 'bg_color': navy, 'font_color': '#FFFFFF', 'valign': 'vcenter'}
        total_label = workbook.add_format(total_band)
        total_quantity = workbook.add_format({**total_band, 'num_format': quantity_format})
        group_total = workbook.add_format({**total_band, 'num_format': money_format, 'font_size': 13})
        leftovers = {
            'none': workbook.add_format({'bg_color': '#DDF2E5', 'font_color': '#17633A',
                                         'bold': True, 'valign': 'vcenter', 'num_format': quantity_format}),
            'unpriced': workbook.add_format({'bg_color': '#FCE7E6', 'font_color': '#A8261A',
                                             'bold': True, 'valign': 'vcenter', 'num_format': quantity_format}),
        }
        row_formats = []
        for background in ('#FFFFFF', '#F3F6FA'):
            base = {'bg_color': background, 'valign': 'vcenter'}
            row_formats.append({
                'text': workbook.add_format(base),
                'name': workbook.add_format({**base, 'bold': True}),
                'quantity': workbook.add_format({**base, 'num_format': quantity_format}),
                'money': workbook.add_format({**base, 'num_format': money_format}),
                'subtotal': workbook.add_format({**base, 'num_format': money_format, 'bold': True}),
                'total': workbook.add_format({**base, 'num_format': money_format, 'bold': True, 'font_color': navy}),
            })
        for column, width in enumerate((28, 13, 31, 12, 24, 26, 16, 12, 20)):
            sheet.set_column(column, column, width)
        sheet.hide_gridlines(2)
        sheet.merge_range(0, 0, 0, 8,
                          f"{report['company'].name} · Productos con presentaciones", title)
        sheet.set_row(0, 30)
        currency = report['currency']
        sheet.merge_range(1, 0, 1, 8,
                          f"Moneda: {currency.name} | Las presentaciones más grandes se arman primero | El total suma solo lo que tiene precio", note)
        for first, last, label, value, color, num_format in (
            (0, 2, 'TOTAL CON PRECIO', report['total'], navy, f'"{currency.symbol} " {money_format}'),
            (3, 5, 'UNIDADES EN STOCK', report['total_units'], '#1E293B', quantity_format),
            (6, 8, 'UNIDADES SIN PRECIO', report['unpriced_units'], '#A8261A', quantity_format),
        ):
            card = {'bg_color': '#F3F6FA', 'left': 2, 'left_color': color, 'bold': True}
            label_style = workbook.add_format({**card, 'font_color': '#5C6F89'})
            value_style = workbook.add_format({**card, 'font_color': color, 'font_size': 22,
                                               'num_format': num_format, 'align': 'left'})
            sheet.merge_range(3, first, 3, last, label, label_style)
            sheet.merge_range(4, first, 4, last, value, value_style)
        sheet.set_row(3, 21)
        sheet.set_row(4, 34)
        sheet.write_row(6, 0, ['Producto', 'Stock', 'Presentación', 'Cant.', 'Unid. por presentación',
                               'Precio por presentación', 'Subtotal', 'Sobran', 'Total producto'], header)
        sheet.set_row(6, 27)
        index = 7
        for section in report['sections']:
            sheet.merge_range(index, 0, index, 8, section['name'], category)
            index += 1
            for product_index, row in enumerate(section['rows']):
                name, quantity, breakdown, remaining, unpriced_leftovers, total, _unpriced_units = row
                style = row_formats[product_index % 2]
                leftover_style = leftovers.get('unpriced' if unpriced_leftovers else 'none' if not remaining else '')
                last = index + len(breakdown) - 1
                for column, value, cell_format in (
                    (0, name, style['name']), (1, quantity, style['quantity']),
                    (7, remaining, leftover_style or style['quantity']), (8, total, style['total']),
                ):
                    if index == last:
                        sheet.write(index, column, value, cell_format)
                    else:
                        sheet.merge_range(index, column, last, column, value, cell_format)
                for line in breakdown:
                    label, count, units, price, subtotal = line
                    sheet.write(index, 2, label, style['text'])
                    sheet.write(index, 3, count, style['quantity'])
                    sheet.write(index, 4, units, style['quantity'])
                    sheet.write(index, 5, price if price is not None else ('Sin precio' if count else None), style['money'])
                    sheet.write(index, 6, subtotal, style['subtotal'])
                    sheet.set_row(index, 22)
                    index += 1
        if not report['sections']:
            sheet.merge_range(index, 0, index, 8, 'No hay productos con presentaciones activas.')
        else:
            sheet.write_row(index, 0, ['TOTAL GENERAL', '', '', '', '', '', '', ''], total_label)
            sheet.write_number(index, 1, report['total_units'], total_quantity)
            leftover_style = leftovers['unpriced'] if report['has_unpriced_leftovers'] else total_quantity
            sheet.write_number(index, 7, report['loose_units'], leftover_style)
            sheet.write_number(index, 8, report['total'], group_total)
            sheet.set_row(index, 26)
            sheet.merge_range(index + 2, 0, index + 2, 8, 'Verde = sin sobrantes. Rojo = unidades sobrantes sin precio.', note)
        sheet.freeze_panes(7, 0)
        sheet.set_landscape()
        sheet.fit_to_pages(1, 0)
        sheet.repeat_rows(6)

    def _write_category_sections(self, sheet, sections, row_key, column_count, category_format):
        index = 3
        for section in sections:
            sheet.merge_range(index, 0, index, column_count - 1, section['name'], category_format)
            index += 1
            for row in section[row_key]:
                sheet.write_row(index, 0, row)
                index += 1
        if not sections:
            sheet.write(index, 0, 'No hay productos para este reporte.')
            index += 1
        return index
