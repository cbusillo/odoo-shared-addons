import { usePlugin } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useBus } from "@web/core/utils/hooks";
import { Many2OneField, buildM2OFieldDescription } from "@web/views/fields/many2one/many2one_field";
import {
    DirectScannerPlugin,
    HOLD_FOR_REVIEW,
    canUseDirectScanner,
    keepsEveryScan,
    useDirectScan,
} from "./direct_scanner_plugin";
import { ScanTally } from "./scan_tally";

/**
 * @typedef {{ controller: object, root: object, scanner: DirectScannerPlugin, code: string, isStillOpen: () => boolean, isAway: boolean }} ScreenScan
 * @typedef {(scan: ScreenScan) => Promise<string | boolean | symbol | void> | string | boolean | symbol | void} ScreenHandler
 */

/**
 * A form or list view whose screen takes direct scans. Register the result in the `views` registry under its
 * own name and set that name as the view's `js_class`.
 *
 * @template {{ Controller: Function }} View
 * @param {View} view the view it extends, imported from its module, such as `formView` or stock's
 *   `InventoryReportListView`
 * @param {ScreenHandler} onScan
 * @returns {View}
 */
export function withDirectScans(view, onScan) {
    class DirectScanController extends view.Controller {
        setup() {
            super.setup();
            if (canUseDirectScanner()) {
                const scanner = usePlugin(DirectScannerPlugin);
                useDirectScan(
                    this.rootRef,
                    (code, opened, context) => onScan({ controller: this, scanner, code, ...opened, ...context }),
                    {
                        atArrival: () => whatIsOpen(this),
                    }
                );
                // Odoo asks every field for its changes before it saves, discards or leaves a record.
                const handOver = () => ScanTally.of(this.model.root).commit();
                useBus(this.model.bus, "NEED_LOCAL_CHANGES", ({ detail }) => detail.proms.push(handOver()));
                useBus(this.model.bus, "WILL_SAVE_URGENTLY", handOver);
            }
        }
    }
    return { ...view, Controller: DirectScanController };
}

/**
 * A one2many field that shows the pieces scanned onto its lines and not saved yet, with Undo. Use it on the
 * lines field of a form made by `withDirectScans` whose handler adds pieces with `isInstant`.
 *
 * @param {{ component: Function }} field a field description whose component shows Odoo's `web.X2ManyField`
 *   template, such as `x2ManyField`
 */
export function withScanTally(field) {
    const Field = field.component;
    if (Field.template !== "web.X2ManyField") {
        throw new Error(`${Field.name} doesn't show Odoo's x2many template, so it can't show a scan tally.`);
    }
    class ScanTallyField extends Field {
        static template = "direct_scanner.ScanTallyField";

        setup() {
            super.setup();
            this.directScanner = canUseDirectScanner() ? usePlugin(DirectScannerPlugin) : null;
        }

        get tally() {
            return ScanTally.of(this.props.record);
        }

        describeWaiting({ line, part, count, target }) {
            const total = this.tally.countFor({ line, part, target });
            return line
                ? _t("%(part)s +%(count)s (%(total)s)", { part: part.display_name, count, total })
                : _t("%(part)s +%(count)s (new line)", { part: part.display_name, count });
        }

        undoScan() {
            const undo = () => this.tally.undoLast();
            return this.directScanner ? this.directScanner.inTurn(undo) : undo();
        }
    }
    return { ...field, component: ScanTallyField };
}

function whatIsOpen(controller) {
    const { root } = controller.model;
    const { resId } = root;
    const isStillOpen = () =>
        Boolean(controller.rootRef()?.isConnected) && controller.model.root === root && root.resId === resId;
    return { root, isStillOpen };
}

/**
 * A many2one field widget whose empty input takes a direct scan. Register the result in the `fields` registry
 * under its own name and set that name as the field's `widget`.
 *
 * @param {{ component: Function }} field a field description, imported from its module, whose component shows
 *   Odoo's `Many2One`, or a subclass of it, under the name `Many2One`, such as account's `accountProductField`
 */
export function withScanFill(field) {
    const Field = field.component;
    const Input = Field.components?.Many2One;
    if (!Input) {
        throw new Error(`${Field.name} shows no Many2One, so it can't take scans.`);
    }
    class ScanFillField extends Field {
        static components = { ...Field.components, Many2One: scanFill(Input) };
    }
    return { ...field, component: ScanFillField };
}

/** The widget's own many2one input, filled by a direct scan while it is empty and has the cursor. */
function scanFill(Input) {
    return class ScanFillMany2One extends Input {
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
            if (keepsEveryScan()) {
                return HOLD_FOR_REVIEW;
            }
            this.directScanner.warn(_t("You moved on before Odoo found that code. Scan again."));
        }
    };
}

registry
    .category("fields")
    .add("direct_scanner_many2one", withScanFill(buildM2OFieldDescription(Many2OneField)));
