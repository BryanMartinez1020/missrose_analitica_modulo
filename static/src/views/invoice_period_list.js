/** @odoo-module **/

import { onWillStart, useState } from "@odoo/owl";
import { localization } from "@web/core/l10n/localization";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";
import { ListController } from "@web/views/list/list_controller";
import { listView } from "@web/views/list/list_view";

const { DateTime } = luxon;
const PERIOD_FILTER = "miss_rose_invoice_period";
const INVOICE_TOTAL = "amount_total_signed";
const DOCUMENT_TYPE = "l10n_latam_document_type_id";
const INVOICE_TYPE_FILTER = "miss_rose_invoice_type";

class MissRoseInvoiceListController extends ListController {
    static template = "missrose_analitica_modulo.InvoicePeriodList";

    setup() {
        super.setup();
        this.orm = useService("orm");
        this.searchModel = this.env.searchModel;
        const now = DateTime.local();
        this.currentYear = String(now.year);
        this.months = Array.from({ length: 12 }, (_, index) => ({
            value: String(index + 1),
            label: DateTime.fromObject({ year: now.year, month: index + 1 })
                .setLocale(localization.code.replace(/_/g, "-"))
                .toLocaleString({ month: "long" }),
        }));
        this.years = [this.currentYear];
        this.invoiceTypes = [
            { code: "01", label: _t("Consumidor final") },
            { code: "03", label: _t("Crédito fiscal") },
        ];
        this.hasInvoiceTypes = false;
        const activePeriod = this.activePeriod?.invoicePeriod;
        this.period = useState({ month: activePeriod?.month || "", year: activePeriod?.year || "" });
        useBus(this.searchModel, "update", () => {
            const applied = this.activePeriod?.invoicePeriod;
            if (this.appliedPeriod && !applied) {
                this.period.month = "";
                this.period.year = "";
            }
            this.appliedPeriod = applied;
        });
        this.appliedPeriod = activePeriod;

        onWillStart(async () => {
            const groupBy = "invoice_date:year";
            const [{ groups }, fields] = await Promise.all([
                this.orm.webReadGroup(
                    this.props.resModel, this.searchModel.globalDomain, [], [groupBy],
                    { context: this.props.context }
                ),
                this.orm.call(this.props.resModel, "fields_get", [[DOCUMENT_TYPE]], {
                    attributes: ["type"], context: this.props.context,
                }),
            ]);
            this.hasInvoiceTypes = DOCUMENT_TYPE in fields;
            const years = groups.map((group) => group.__range?.[groupBy]?.from?.slice(0, 4));
            this.years = [...new Set([this.currentYear, this.period.year, ...years].filter(Boolean))]
                .sort((a, b) => Number(b) - Number(a));
        });
    }

    get activePeriod() {
        return this.searchModel.getSearchItems(
            (item) => item.name === PERIOD_FILTER && item.isActive
        )[0];
    }

    changeMonth(event) {
        this.period.month = event.target.value;
        if (this.period.month && !this.period.year) {
            this.period.year = this.currentYear;
        }
    }

    changeYear(event) {
        this.period.year = event.target.value;
        if (!this.period.year) {
            this.period.month = "";
        }
    }

    get activeInvoiceType() {
        return this.searchModel.getSearchItems(
            (item) => item.name === INVOICE_TYPE_FILTER && item.isActive
        )[0];
    }

    changeInvoiceType(event) {
        const selected = this.invoiceTypes.find(({ code }) => code === event.target.value);
        const previous = this.activeInvoiceType;
        if (previous && selected) {
            this.searchModel.blockNotification = true;
            try {
                this.searchModel.deactivateGroup(previous.groupId);
            } finally {
                this.searchModel.blockNotification = false;
            }
        } else if (previous) {
            this.searchModel.deactivateGroup(previous.groupId);
        }
        if (selected) {
            this.searchModel.createNewFilters([{
                name: INVOICE_TYPE_FILTER,
                description: selected.label,
                domain: [[`${DOCUMENT_TYPE}.code`, "=", selected.code]],
                invoiceType: selected.code,
            }]);
        }
    }

    get amountOrder() {
        const first = this.model.root?.orderBy[0];
        return first?.name === INVOICE_TOTAL && !first.asc ? "highest" : "";
    }

    async changeAmountOrder(event) {
        const orderBy = event.target.value === "highest"
            ? [
                { name: INVOICE_TOTAL, asc: false },
                { name: "commercial_partner_id", asc: true },
                ...this.archInfo.defaultOrder,
            ]
            : this.archInfo.defaultOrder;
        await this.model.root.load({ offset: 0, orderBy });
    }

    async openRecord(record) {
        await this.actionService.doAction("account.action_move_out_invoice_type", {
            viewType: "form",
            props: { resId: record.resId },
        });
    }

    async applyPeriod() {
        const { month, year } = this.period;
        const previous = this.activePeriod;
        if ((previous?.invoicePeriod.year || "") === year &&
            (previous?.invoicePeriod.month || "") === month) {
            await this.model.load();
            return;
        }
        if (previous && year) {
            this.searchModel.blockNotification = true;
            try {
                this.searchModel.deactivateGroup(previous.groupId);
            } finally {
                this.searchModel.blockNotification = false;
            }
        } else if (previous) {
            this.searchModel.deactivateGroup(previous.groupId);
        }
        if (year) {
            const start = DateTime.fromObject({ year: Number(year), month: Number(month) || 1 });
            const end = start.plus(month ? { months: 1 } : { years: 1 });
            const monthName = this.months.find((option) => option.value === month)?.label;
            this.searchModel.createNewFilters([{
                name: PERIOD_FILTER,
                description: monthName ? `${monthName} ${year}` : _t("Año %s", year),
                domain: [
                    ["invoice_date", ">=", start.toISODate()],
                    ["invoice_date", "<", end.toISODate()],
                ],
                invoicePeriod: { month, year },
            }]);
        }
    }
}

registry.category("views").add("miss_rose_invoice_period_list", {
    ...listView,
    Controller: MissRoseInvoiceListController,
});
