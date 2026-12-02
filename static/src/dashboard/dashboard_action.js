/** @odoo-module **/

import { useSubEnv } from "@odoo/owl";
import { SpreadsheetDashboardAction } from "@spreadsheet_dashboard/bundle/dashboard_action/dashboard_action";
import { registry } from "@web/core/registry";

class MissRoseDashboardAction extends SpreadsheetDashboardAction {
    setup() {
        const { orm, action } = this.env.services;
        const allowed_company_ids = [this.props.action.context.miss_rose_company_id];
        const scope = (context) => ({ ...context, allowed_company_ids });
        // The spreadsheet loader, its data sources and the filter widgets share this ORM.
        const scopedOrm = Object.assign(Object.create(orm), {
            call(model, method, args, kwargs) {
                return orm.call.call(this, model, method, args, {
                    ...kwargs,
                    context: scope(kwargs?.context),
                });
            },
        });
        const scopedAction = {
            ...action,
            loadAction: (request, context) => action.loadAction(request, scope(context)),
            doAction: (request, options) =>
                action.doAction(request, {
                    ...options,
                    additionalContext: scope(options?.additionalContext),
                }),
        };
        useSubEnv({ services: { ...this.env.services, orm: scopedOrm, action: scopedAction } });
        super.setup();
    }
}

registry.category("actions").add("action_miss_rose_spreadsheet_dashboard", MissRoseDashboardAction, {
    force: true,
});
