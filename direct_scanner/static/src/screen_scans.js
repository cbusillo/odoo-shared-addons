import { usePlugin } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { Many2One } from "@web/views/fields/many2one/many2one";
import { DirectScannerPlugin, canUseDirectScanner, useDirectScan } from "./direct_scanner_plugin";

/**
 * @typedef {{ controller: object, root: object, scanner: DirectScannerPlugin, code: string, isStillOpen: () => boolean }} ScreenScan
 * @typedef {(scan: ScreenScan) => Promise<string | boolean | void> | string | boolean | void} ScreenHandler
 */

/**
 * A form or list view whose screen takes direct scans. Register the result in the `views` registry under its
 * own name and set that name as the view's `js_class`.
 *
 * @template {{ Controller: Function }} View
 * @param {View} view the view it extends, such as `formView` or a view already in the `views` registry
 * @param {ScreenHandler} onScan
 * @returns {View}
 */
export function withDirectScans(view, onScan) {
    class DirectScanController extends view.Controller {
        setup() {
            super.setup();
            if (canUseDirectScanner()) {
                const scanner = usePlugin(DirectScannerPlugin);
                useDirectScan(this.rootRef, (code, opened) => onScan({ controller: this, scanner, code, ...opened }), {
                    atArrival: () => whatIsOpen(this),
                });
            }
        }
    }
    return { ...view, Controller: DirectScanController };
}

function whatIsOpen(controller) {
    const { root } = controller.model;
    const { resId } = root;
    const isStillOpen = () =>
        Boolean(controller.rootRef()?.isConnected) && controller.model.root === root && root.resId === resId;
    return { root, isStillOpen };
}

/** Odoo's many2one input, filled by a direct scan while it is empty and has the cursor. */
export class ScanFillMany2One extends Many2One {
    setup() {
        super.setup();
        if (canUseDirectScanner()) {
            this.directScanner = usePlugin(DirectScannerPlugin);
            useDirectScan(this.rootRef, (code, wasWaiting) => this.fillFromScan(code, wasWaiting), {
                onlyFocused: true,
                atArrival: () => this.isWaitingForScan,
            });
        }
    }

    get isWaitingForScan() {
        const { readonly, value } = this.props;
        return !readonly && !value && Boolean(this.rootRef()?.contains(document.activeElement));
    }

    async fillFromScan(code, wasWaiting) {
        if (!wasWaiting) {
            return false;
        }
        if (!this.isWaitingForScan) {
            return this.movedOn();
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
            return this.movedOn();
        }
        await this.update({ id: found.id, display_name: found.display_name });
        return true;
    }

    movedOn() {
        this.directScanner.warn(_t("You moved on before Odoo found that code. Scan again."));
    }
}

/**
 * A many2one field widget whose empty input takes a direct scan. Register the result in the `fields` registry
 * under its own name and set that name as the field's `widget`.
 *
 * @param {{ component: Function }} field a field description whose template shows Odoo's `Many2One`, such as
 *   `many2one` or `account_product_field` from the `fields` registry
 */
export function withScanFill(field) {
    const Field = field.component;
    class ScanFillField extends Field {
        static components = { ...Field.components, Many2One: ScanFillMany2One };
    }
    return { ...field, component: ScanFillField };
}

const fieldWidgets = registry.category("fields");
fieldWidgets.add("direct_scanner_many2one", withScanFill(fieldWidgets.get("many2one")));
