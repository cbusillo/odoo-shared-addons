import { usePlugin } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { patch } from "@web/core/utils/patch";
import { Many2One } from "@web/views/fields/many2one/many2one";
import { FormController } from "@web/views/form/form_controller";
import { ListController } from "@web/views/list/list_controller";
import { DirectScannerPlugin, useDirectScan } from "./direct_scanner_plugin";

/**
 * @typedef {{ controller: FormController | ListController, scanner: DirectScannerPlugin, code: string }} ScreenScan
 * @typedef {(scan: ScreenScan) => Promise<string | boolean | void> | string | boolean | void} ScreenHandler
 */

const screenHandlers = registry.category("direct_scanner.screens");

function useScreenHandler(controller, viewType) {
    const handler = screenHandlers.get(`${controller.props.resModel}/${viewType}`, null);
    if (handler) {
        const scanner = usePlugin(DirectScannerPlugin);
        useDirectScan(controller.rootRef, (code) => handler({ controller, scanner, code }));
    }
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
        this.directScanner = usePlugin(DirectScannerPlugin);
        useDirectScan(this.rootRef, (code) => this.fillFromScan(code), { onlyFocused: true });
    },

    async fillFromScan(code) {
        const { domain, readonly, relation, value } = this.props;
        if (readonly || value) {
            return false;
        }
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
        await this.update({ id: found.id, display_name: found.display_name });
    },
});
