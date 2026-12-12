import { Plugin, onMounted, onWillUnmount, signal, useListener, usePlugin } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { NotificationPlugin } from "@web/core/notifications/notification_plugin";
import { ORM } from "@web/core/orm_plugin";
import { services } from "@web/core/services";
import { UIPlugin } from "@web/core/ui/ui_plugin";
import { session } from "@web/session";
import { ActionPlugin } from "@web/webclient/actions/action_plugin";
import { BARCODE_SCANNER_PAGE, REFUSED, ScanAssembler, findScanLayout } from "./scan_report";

const HONEYWELL = 0x0c2e;
const HONEYWELL_OUTPUT_REPORT = 254;
const HONEYWELL_HID_POS = 1;

const REFUSAL_MESSAGES = {
    [REFUSED.busy]: _t("Odoo was still working on the last scan. Scan this one again."),
    [REFUSED.cutOff]: _t("That scan was cut off. Scan again."),
    [REFUSED.unreadable]: _t("Odoo couldn't read that scan. Scan again."),
};

export function canUseDirectScanner() {
    return Boolean(session.direct_scanner_enabled && navigator.hid);
}

export class DirectScannerPlugin extends Plugin {
    scanners = signal([]);

    /** @private */
    action = usePlugin(ActionPlugin);
    /** @private */
    notification = usePlugin(NotificationPlugin);
    /** @private */
    orm = usePlugin(ORM);
    /** @private */
    ui = usePlugin(UIPlugin);
    /** @private */
    assemblers = new Map();
    /** @private */
    screenHandlers = new Set();
    /** @private */
    isHandlingScan = false;
    /** @private */
    closeQuestion = () => {};

    setup() {
        if (!canUseDirectScanner()) {
            return;
        }
        useListener(navigator.hid, "connect", ({ device }) => this.open(device));
        useListener(navigator.hid, "disconnect", ({ device }) => this.onDisconnect(device));
        useListener(window, "blur", () => this.onBlur());
        this.reconnect();
    }

    async connect() {
        const devices = await navigator.hid.requestDevice({
            filters: [{ usagePage: BARCODE_SCANNER_PAGE }],
        });
        if (!devices.length) {
            this.notification.add(
                _t(
                    "No scanner was chosen. If yours isn't listed, switch it to USB HID mode and try again."
                ),
                { type: "info" }
            );
            return;
        }
        const opened = await Promise.all(devices.map((device) => this.open(device)));
        if (!opened.some(Boolean)) {
            this.notification.add(
                _t(
                    "Odoo couldn't use that scanner. Unplug its base, plug it back in, and try again."
                ),
                { type: "danger" }
            );
        }
    }

    addScreenHandler(handler) {
        this.screenHandlers.add(handler);
        return () => this.screenHandlers.delete(handler);
    }

    /** @private */
    async reconnect() {
        const devices = await navigator.hid.getDevices();
        await Promise.all(devices.map((device) => this.open(device)));
    }

    /** @private */
    async open(device) {
        if (this.assemblers.has(device)) {
            return true;
        }
        const layout = findScanLayout(device.collections);
        if (!layout) {
            return false;
        }
        this.assemblers.set(device, new ScanAssembler(layout));
        try {
            if (!device.opened) {
                await device.open();
            }
        } catch (error) {
            console.warn("The barcode scanner could not be opened", error);
            this.assemblers.delete(device);
            return false;
        }
        await this.askHoneywellToUseHidPos(device);
        if (!this.assemblers.has(device)) {
            return false;
        }
        device.addEventListener("inputreport", (event) => this.onReport(event));
        this.scanners.set([...this.scanners(), device]);
        return true;
    }

    // https://prod-edam.honeywell.com/content/dam/honeywell-edam/sps/siot/ja/products/barcode-scan-engines-modules-and-decoding-software/2d-barcode-scan-engines/common/documents/sps-siot-optical-sensing-usb-interfaces-app-note-usb-ciid-178783.pdf#page=16
    /** @private */
    async askHoneywellToUseHidPos(device) {
        if (device.vendorId !== HONEYWELL) {
            return;
        }
        try {
            await device.sendFeatureReport(
                HONEYWELL_OUTPUT_REPORT,
                new Uint8Array([HONEYWELL_HID_POS])
            );
        } catch (error) {
            console.debug("This Honeywell scanner needs no output switch", error);
        }
    }

    /** @private */
    onDisconnect(device) {
        if (!this.assemblers.delete(device)) {
            return;
        }
        this.scanners.set(this.scanners().filter((scanner) => scanner !== device));
        this.notification.add(_t("Scanner disconnected."), { type: "warning" });
    }

    /** @private */
    onBlur() {
        if (document.hasFocus()) {
            return;
        }
        for (const assembler of this.assemblers.values()) {
            assembler.interrupt(REFUSED.background);
        }
    }

    /** @private */
    get refusal() {
        if (!document.hasFocus()) {
            return REFUSED.background;
        }
        return this.isHandlingScan || this.ui.isBlocked() ? REFUSED.busy : null;
    }

    /** @private */
    async onReport({ device, reportId, data, timeStamp }) {
        const assembler = this.assemblers.get(device);
        if (assembler?.layout.reportId !== reportId) {
            return;
        }
        const scan = assembler.add(data, this.refusal, timeStamp);
        if (scan?.code) {
            await this.accept(scan.code);
        } else if (scan && REFUSAL_MESSAGES[scan.refused]) {
            this.notification.add(REFUSAL_MESSAGES[scan.refused], { type: "warning" });
        }
    }

    /** @private */
    async accept(code) {
        this.isHandlingScan = true;
        this.closeQuestion();
        try {
            if (await this.giveToScreen(code)) {
                this.notification.add(_t("Scanned %s", code), { type: "info" });
            } else if (this.ui.activeElement() !== document) {
                this.notification.add(
                    _t("This window doesn't take scans. Close it, then scan again."),
                    {
                        title: _t("Scanned %s", code),
                        type: "warning",
                    }
                );
            } else {
                this.offer(code, await this.orm.call("direct.scanner", "find", [code]));
            }
        } finally {
            this.isHandlingScan = false;
        }
    }

    /** @private */
    async giveToScreen(code) {
        const active = this.ui.activeElement();
        const handler = [...this.screenHandlers].findLast(({ element }) =>
            active.contains(element())
        );
        return Boolean(handler) && (await handler.onScan(code)) !== false;
    }

    /** @private */
    offer(code, matches) {
        const title = _t("Scanned %s", code);
        if (!matches.length) {
            this.notification.add(_t("Odoo doesn't know this code."), { title, type: "warning" });
            return;
        }
        const [first, ...others] = matches;
        const question = others.length
            ? _t("This code matches more than one record. Which one do you want?")
            : _t("Open %s?", first.label);
        this.closeQuestion = this.notification.add(question, {
            title,
            type: "info",
            sticky: true,
            buttons: matches.map(({ label, action }) => ({
                name: others.length ? label : _t("Open"),
                primary: !others.length,
                onClick: () => this.openMatch(action),
            })),
        });
    }

    /** @private */
    openMatch(action) {
        this.closeQuestion();
        return this.action.doAction(action);
    }
}

services.add(DirectScannerPlugin);

/**
 * @param {() => HTMLElement | null} element
 * @param {(code: string) => Promise<boolean | void> | boolean | void} onScan
 */
export function useDirectScan(element, onScan) {
    const scanner = usePlugin(DirectScannerPlugin);
    let stop;
    onMounted(() => {
        stop = scanner.addScreenHandler({ element, onScan });
    });
    onWillUnmount(() => stop());
}
