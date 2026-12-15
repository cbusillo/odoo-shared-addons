import { usePlugin } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { patch } from "@web/core/utils/patch";
import { Many2One } from "@web/views/fields/many2one/many2one";
import { FormController } from "@web/views/form/form_controller";
import { ListController } from "@web/views/list/list_controller";
import { DirectScannerPlugin, canUseDirectScanner, useDirectScan } from "./direct_scanner_plugin";

/**
 * @typedef {{ controller: FormController | ListController, root: object, scanner: DirectScannerPlugin, code: string, isStillOpen: () => boolean }} ScreenScan
 * @typedef {(scan: ScreenScan) => Promise<string | boolean | void> | string | boolean | void} ScreenHandler
 */

const screenHandlers = registry.category("direct_scanner.screens");

function useScreenHandler(controller, viewType) {
    const handler = screenHandlers.get(`${controller.props.resModel}/${viewType}`, null);
    if (!handler || !canUseDirectScanner()) {
        return;
    }
    const scanner = usePlugin(DirectScannerPlugin);
    useDirectScan(
        controller.rootRef,
        (code, opened) => handler({ controller, scanner, code, ...opened }),
        { atArrival: () => whatIsOpen(controller) }
    );
}

function whatIsOpen(controller) {
    const { root } = controller.model;
    const { resId } = root;
    const isStillOpen = () =>
        Boolean(controller.rootRef()?.isConnected) &&
        controller.model.root === root &&
        root.resId === resId;
    return { root, isStillOpen };
}

patch(FormController.prototype, {
    setup() {
        super.setup();
        useScreenHandler(this, "form");
    },
});

patch(ListController.prototype, {
    setup() {
        super.setup();
        useScreenHandler(this, "list");
    },
});

patch(Many2One.prototype, {
    setup() {
        super.setup();
        if (canUseDirectScanner()) {
            this.directScanner = usePlugin(DirectScannerPlugin);
            useDirectScan(this.rootRef, (code, wasWaiting) => this.fillFromScan(code, wasWaiting), {
                onlyFocused: true,
                atArrival: () => this.isWaitingForScan,
            });
        }
    },

    get isWaitingForScan() {
        const { readonly, value } = this.props;
        return !readonly && !value && Boolean(this.rootRef()?.contains(document.activeElement));
    },

    async fillFromScan(code, wasWaiting = this.isWaitingForScan) {
        if (!wasWaiting) {
            return false;
        }
        if (!this.isWaitingForScan) {
            this.directScanner.warn(_t("You moved on before Odoo found that code. Scan again."));
            return;
        }
        const { domain, relation } = this.props;
        const found = await this.directScanner.findForField(
            relation,
            code,
            typeof domain === "function" ? domain() : domain
        );
        if (!found) {
            return false;
        }
        if (!found.fits) {
            this.directScanner.warn(_t("%s can't be used in this field.", found.display_name));
            return;
        }
        if (!this.isWaitingForScan) {
            this.directScanner.warn(_t("You moved on before Odoo found that code. Scan again."));
            return;
        }
        await this.update({ id: found.id, display_name: found.display_name });
        return true;
    },
});
