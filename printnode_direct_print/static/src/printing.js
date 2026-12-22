import { Component, t, usePlugin, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { ORM } from "@web/core/orm_plugin";
import { patch } from "@web/core/utils/patch";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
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

class FindPrinters extends Component {
    static template = "printnode_direct_print.FindPrinters";
    props = useProps(standardWidgetProps);
    orm = usePlugin(ORM);
    action = useService("action");

    async findPrinters() {
        const result = await this.orm.call("printnode.printer", "action_discover", [], {
            reload_catalog_view: false,
        });
        await this.action.doAction(result);
    }
}

registry.category("ir.actions.report handlers").add("printnode_direct_print", printReport);
registry.category("view_widgets").add("printnode_find_printers", { component: FindPrinters });

const downloadAction = "printnode_direct_print.download_pdf";

class PrintMenuRow extends Component {
    static template = "printnode_direct_print.ReportMenuItem";
    static components = { DropdownItem };
    props = useProps({
        item: t.object(),
        onPrint: t.function(),
        onDownload: t.function(),
        itemClass: t.string().optional(),
        ariaLabel: t.string().optional(),
        printIcon: t.boolean().optional(),
    });

    get printAttrs() {
        return this.props.ariaLabel ? { "aria-label": this.props.ariaLabel } : {};
    }

    get downloadAttrs() {
        return {
            type: "button",
            "aria-label": _t("Download %s as PDF", this.props.item.description),
            "data-tooltip": _t("Download PDF"),
        };
    }
}

patch(ActionMenus.prototype, {
    get PrintMenuRow() {
        return PrintMenuRow;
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
    if (!action.params?.reportId) {
        return;
    }
    await env.services.action.doAction(action.params.reportId, {
        ...options,
        downloadPrintNodePdf: true,
    });
});
