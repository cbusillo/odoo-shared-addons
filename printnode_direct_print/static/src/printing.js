import { usePlugin } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { ORM } from "@web/core/orm_plugin";
import { patch } from "@web/core/utils/patch";
import { ActionMenus } from "@web/search/action_menus/action_menus";

export async function routeReport(action, orm) {
    if (!action.printnode_direct || action.report_type !== "qweb-pdf") {
        return false;
    }
    await orm.call("ir.actions.report", "printnode_print", [[action.id]], {
        res_ids:
            action.data && Object.keys(action.data).length
                ? null
                : action.context?.active_ids || [],
        data: action.data || null,
        context: action.context || {},
    });
    return true;
}

export function printReport(action, { downloadPrintNodePdf }) {
    if (downloadPrintNodePdf) {
        return false;
    }
    return routeReport(action, usePlugin(ORM));
}

export function myPrintersItem() {
    const orm = usePlugin(ORM);
    const action = useService("action");
    return {
        type: "item",
        id: "my_printers",
        description: _t("My printers"),
        sequence: 55,
        callback: async () => {
            const description = await orm.call("printnode.preference", "action_my_printers", []);
            await action.doAction(description);
        },
    };
}

registry.category("ir.actions.report handlers").add("printnode_direct_print", printReport);
registry.category("user_menuitems").add("printnode_my_printers", myPrintersItem);

const downloadAction = "printnode_direct_print.download_pdf";

patch(ActionMenus.prototype, {
    get downloadPdfLabel() {
        return _t("Download PDF");
    },

    async downloadPrintReport(item) {
        if (await this.props.shouldExecuteAction(item)) {
            await this.executeAction({
                id: {
                    type: "ir.actions.client",
                    tag: downloadAction,
                    params: { reportId: item.action.id },
                },
            });
        }
    },
});

registry.category("actions").add(downloadAction, async (env, action, options) => {
    await env.services.action.doAction(action.params.reportId, {
        ...options,
        downloadPrintNodePdf: true,
    });
});
