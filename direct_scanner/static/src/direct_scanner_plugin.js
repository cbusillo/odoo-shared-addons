import {
    Plugin,
    onMounted,
    onWillDestroy,
    onWillUnmount,
    signal,
    useListener,
    usePlugin,
} from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { NotificationPlugin } from "@web/core/notifications/notification_plugin";
import { ORM } from "@web/core/orm_plugin";
import { services } from "@web/core/services";
import { UIPlugin } from "@web/core/ui/ui_plugin";
import { session } from "@web/session";
import { ActionPlugin } from "@web/webclient/actions/action_plugin";
import { ScanFeedback } from "./scan_feedback";
import {
    BARCODE_SCANNER_PAGE,
    REFUSED,
    ScanAssembler,
    beepReport,
    findErrorBeep,
    findScanLayout,
} from "./scan_report";

const { DateTime } = luxon;

const HONEYWELL = 0x0c2e;
const RECENT_SCAN_COUNT = 10;
export const TEST_SCAN_WAIT_MS = 10000;
const HONEYWELL_OUTPUT_REPORT = 254;
const HONEYWELL_HID_POS = 1;

const REFUSAL_MESSAGES = {
    [REFUSED.busy]: _t("Odoo was still working on the last scan. Scan this one again."),
    [REFUSED.cutOff]: _t("That scan was cut off. Scan again."),
    [REFUSED.unreadable]: _t("Odoo couldn't read that scan. Scan again."),
};
export const NOTHING_CHANGED = Symbol("nothing changed");
const IGNORED_IN_BACKGROUND = _t("Ignored, because another window was in front.");

export function canUseDirectScanner() {
    return Boolean(session.direct_scanner_enabled && navigator.hid);
}

class ScannerConnection {
    constructor(device, layout, onReport) {
        this.device = device;
        this.assembler = new ScanAssembler(layout);
        this.errorBeep = findErrorBeep(device.collections);
        this.listener = ({ reportId, data, timeStamp }) => {
            if (reportId === layout.reportId) {
                onReport(data, timeStamp);
            }
        };
    }

    async start(shouldUseDevice) {
        this.device.addEventListener("inputreport", this.listener);
        if (!this.device.opened) {
            await this.device.open();
        }
        if (shouldUseDevice() && this.device.vendorId === HONEYWELL) {
            await this.askHoneywellToUseHidPos();
        }
    }

    stop() {
        this.device.removeEventListener("inputreport", this.listener);
    }

    async beepError() {
        if (!this.errorBeep) {
            return;
        }
        try {
            await this.device.sendReport(this.errorBeep.reportId, beepReport(this.errorBeep));
        } catch (error) {
            console.debug("The scanner didn't take the beep", error);
        }
    }

    // https://prod-edam.honeywell.com/content/dam/honeywell-edam/sps/siot/ja/products/barcode-scan-engines-modules-and-decoding-software/2d-barcode-scan-engines/common/documents/sps-siot-optical-sensing-usb-interfaces-app-note-usb-ciid-178783.pdf#page=16
    async askHoneywellToUseHidPos() {
        try {
            await this.device.sendFeatureReport(
                HONEYWELL_OUTPUT_REPORT,
                new Uint8Array([HONEYWELL_HID_POS])
            );
        } catch (error) {
            console.debug("This Honeywell scanner needs no output switch", error);
        }
    }
}

export class DirectScannerPlugin extends Plugin {
    scanners = signal([]);
    /** @type {import("@odoo/owl").Signal<{ id: number, code: string, outcome: string, at: luxon.DateTime }[]>} */
    recentScans = signal([]);

    /** @private */
    action = usePlugin(ActionPlugin);
    /** @private */
    notification = usePlugin(NotificationPlugin);
    /** @private */
    orm = usePlugin(ORM);
    /** @private */
    ui = usePlugin(UIPlugin);
    /** @private */
    connections = new Map();
    /** @private */
    pendingDevices = [];
    /** @private */
    destroyed = false;
    /** @private */
    screenHandlers = new Set();
    /** @private */
    turns = Promise.resolve();
    /** @private */
    closeQuestion = () => {};
    /** @private */
    scanTitle = "";
    /** @private */
    hasAnswered = false;
    /** @private */
    currentScan = null;
    /** @private */
    nextScanId = 1;
    /** @private */
    testScan = null;
    /** @private */
    feedback = new ScanFeedback();

    setup() {
        if (!canUseDirectScanner()) {
            return;
        }
        useListener(navigator.hid, "disconnect", ({ device }) => this.onDisconnect(device));
        useListener(window, "blur", () => this.onBlur());
        if (this.manualConnection) {
            useListener(window, "focus", () => this.openPendingDevices());
            useListener(document, "visibilitychange", () => {
                this.onBlur();
                this.openPendingDevices();
            });
        } else {
            useListener(navigator.hid, "connect", ({ device }) => this.open(device));
            useListener(window, "focus", () => this.reopenClosed());
            this.reconnect();
        }
        onWillDestroy(() => {
            this.destroyed = true;
            this.pendingDevices = [];
            for (const connection of this.connections.values()) {
                if (this.manualConnection) {
                    this.release(connection);
                } else {
                    connection.stop();
                }
            }
        });
    }

    /** @private */
    get manualConnection() {
        return Boolean(session.direct_scanner_manual_connection);
    }

    /** @private */
    get isForeground() {
        return !this.destroyed && document.hasFocus() && !document.hidden;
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
        if (this.manualConnection && !this.isForeground) {
            // The chooser can resolve before the browser restores page focus.
            if (!this.destroyed) {
                this.pendingDevices = devices;
            }
            return;
        }
        return this.openSelectedDevices(devices);
    }

    /** @private */
    openPendingDevices() {
        if (this.isForeground && this.pendingDevices.length) {
            const devices = this.pendingDevices;
            this.pendingDevices = [];
            return this.openSelectedDevices(devices);
        }
    }

    /** @private */
    async openSelectedDevices(devices) {
        const opened = await Promise.all(devices.map((device) => this.open(device)));
        if ((!this.manualConnection || this.isForeground) && !opened.some(Boolean)) {
            this.notification.add(
                _t(
                    "Odoo couldn't use that scanner. Unplug its base, plug it back in, and try again."
                ),
                { type: "danger" }
            );
        }
    }

    async scannerToForget() {
        const devices = await navigator.hid.getDevices();
        const candidates = devices.filter(
            (device) => typeof device.forget === "function" && findScanLayout(device.collections)
        );
        return candidates.find((device) => this.scanners().includes(device)) || candidates[0];
    }

    async forgetDevice(device) {
        try {
            await device.forget();
        } catch (error) {
            console.warn("The barcode scanner could not be forgotten", error);
            this.notification.add(_t("The browser couldn't forget this scanner."), { type: "warning" });
            return false;
        }
        this.pendingDevices = this.pendingDevices.filter((pending) => pending !== device);
        const connection = this.connections.get(device);
        if (connection) {
            this.forget(connection);
        }
    }

    addScreenHandler(handler) {
        this.screenHandlers.add(handler);
        return () => this.screenHandlers.delete(handler);
    }

    /** @private */
    reopenClosed() {
        for (const connection of [...this.connections.values()]) {
            if (connection.isReady && !connection.device.opened) {
                this.forget(connection);
            }
        }
        return this.reconnect();
    }

    /** @private */
    async reconnect() {
        const devices = await navigator.hid.getDevices();
        await Promise.all(devices.map((device) => this.open(device)));
    }

    /** @private */
    async open(device) {
        if (this.manualConnection && !this.isForeground) {
            return false;
        }
        let connection = this.connections.get(device);
        if (connection?.closing) {
            await connection.closing;
            return this.open(device);
        }
        if (connection?.opened) {
            return connection.opened;
        }
        if (!connection) {
            const layout = findScanLayout(device.collections);
            if (!layout) {
                return false;
            }
            connection = new ScannerConnection(device, layout, (data, timeStamp) =>
                this.onReport(connection, data, timeStamp)
            );
            this.connections.set(device, connection);
        }
        connection.opened = this.start(connection);
        return connection.opened;
    }

    /** @private */
    async start(connection) {
        const { device } = connection;
        try {
            await connection.start(() => !this.manualConnection || this.isForeground);
        } catch (error) {
            console.warn("The barcode scanner could not be opened", error);
            this.drop(connection);
        }
        const isCurrent = this.connections.get(device) === connection;
        connection.isReady = isCurrent && !connection.closing;
        if (connection.isReady) {
            this.scanners.set([...this.scanners(), device]);
        }
        return connection.isReady;
    }

    /** @private */
    drop(connection) {
        connection.stop();
        if (this.connections.get(connection.device) === connection) {
            this.connections.delete(connection.device);
        }
    }

    /** @private */
    onDisconnect(device) {
        const connection = this.connections.get(device);
        if (!connection) {
            return;
        }
        const wasInUse = !this.manualConnection || connection.isReady;
        this.forget(connection);
        if (wasInUse) {
            this.notification.add(_t("Scanner disconnected."), { type: "warning" });
        }
    }

    /** @private */
    forget(connection) {
        const { device } = connection;
        this.drop(connection);
        this.scanners.set(this.scanners().filter((scanner) => scanner !== device));
        if (!this.scanners().length) {
            this.testScan?.finish({ status: "cancelled" });
        }
    }

    /** @private */
    onBlur() {
        if (this.manualConnection ? !this.isForeground : !document.hasFocus()) {
            this.interruptScans(REFUSED.background);
            if (this.manualConnection) {
                for (const connection of this.connections.values()) {
                    this.release(connection);
                }
                this.scanners.set([]);
                this.testScan?.finish({ status: "cancelled" });
            }
        }
    }

    /** @private */
    release(connection) {
        if (connection.closing || (!connection.opened && !connection.device.opened)) {
            return;
        }
        connection.stop();
        connection.isReady = false;
        connection.closing = this.closeDevice(connection);
    }

    /** @private */
    async closeDevice(connection) {
        const { device } = connection;
        try {
            if (!device.opened) {
                await connection.opened;
            }
            if (device.opened) {
                await device.close();
            }
        } catch (error) {
            console.warn("The barcode scanner could not be closed", error);
        } finally {
            await connection.opened;
            connection.opened = null;
            connection.closing = null;
        }
    }

    /** @private */
    interruptScans(reason) {
        for (const { assembler } of this.connections.values()) {
            assembler.interrupt(reason);
        }
    }

    /** @private */
    get refusal() {
        if (this.manualConnection ? !this.isForeground : !document.hasFocus()) {
            return REFUSED.background;
        }
        return this.ui.isBlocked() ? REFUSED.busy : null;
    }

    /** @private */
    async onReport(connection, data, timeStamp) {
        const scan = connection.assembler.add(data, this.refusal, timeStamp);
        const isForTest = ![REFUSED.busy, REFUSED.background].includes(scan?.refused);
        if (scan && this.testScan && isForTest) {
            this.takeTestScan(connection, scan);
            return;
        }
        if (scan?.code) {
            const destination = this.destination();
            const recent = this.remember(connection, scan.code, _t("Waiting for the scan before it…"));
            await this.whileBusy(() => this.accept(recent, destination), destination.closeQuestion);
            return;
        }
        if (!scan) {
            return;
        }
        const message = REFUSAL_MESSAGES[scan.refused];
        const recent = this.remember(connection, "", this.refusalMessage(scan));
        if (message && document.hasFocus()) {
            this.notification.add(message, { type: "warning" });
            this.signal(recent, "error");
        }
    }

    /**
     * @private
     * @param {"good" | "error"} kind
     */
    signal(scan, kind) {
        this.feedback.play(kind);
        const connection = scan?.connection;
        const isOpen = connection && this.connections.get(connection.device) === connection;
        if (kind === "error" && isOpen && (!this.manualConnection || connection.isReady)) {
            connection.beepError();
        }
    }

    /**
     * @returns {{ result: Promise<{ status: "arrived" | "refused" | "timedOut" | "cancelled", scan?: object }>, stop: () => void }}
     */
    startTestScan() {
        this.testScan?.finish({ status: "cancelled" });
        this.interruptScans(REFUSED.busy);
        const { promise, resolve } = Promise.withResolvers();
        const test = {
            finish: (result) => {
                if (this.testScan !== test) {
                    return;
                }
                clearTimeout(timer);
                this.testScan = null;
                this.interruptScans(REFUSED.busy);
                resolve(result);
            },
        };
        const timer = setTimeout(() => test.finish({ status: "timedOut" }), TEST_SCAN_WAIT_MS);
        this.testScan = test;
        return { result: promise, stop: () => test.finish({ status: "cancelled" }) };
    }

    /** @private */
    takeTestScan(connection, scan) {
        const outcome = scan.code
            ? _t("Test scan: arrived straight to Odoo.")
            : this.refusalMessage(scan);
        this.signal(
            this.remember(connection, scan.code || "", outcome),
            scan.code ? "good" : "error"
        );
        this.testScan.finish({ status: scan.code ? "arrived" : "refused", scan });
    }

    refusalMessage({ refused }) {
        return REFUSAL_MESSAGES[refused] || IGNORED_IN_BACKGROUND;
    }

    /** @private */
    remember(connection, code, outcome) {
        const scan = { id: this.nextScanId++, connection, code, outcome, at: DateTime.now() };
        this.recentScans.set([scan, ...this.recentScans()].slice(0, RECENT_SCAN_COUNT));
        return scan;
    }

    /** @private */
    describe(scan, outcome) {
        this.recentScans.set(
            this.recentScans().map((recent) =>
                recent.id === scan?.id ? { ...recent, outcome } : recent
            )
        );
    }

    /** @private */
    whileBusy(work, closeQuestion = this.closeQuestion) {
        const turn = this.turns.then(() => {
            closeQuestion();
            return work();
        });
        this.turns = turn.catch(() => {});
        return turn;
    }

    /** @private */
    /** @private */
    destination() {
        return {
            handlers: this.handlersInOrder().map((handler) => ({
                handler,
                arrival: handler.atArrival?.(),
            })),
            takesScans: this.ui.activeElement() === document,
            closeQuestion: this.closeQuestion,
        };
    }

    /** @private */
    async accept(recent, destination) {
        this.scanTitle = _t("Scanned %s", recent.code);
        this.currentScan = recent;
        this.describe(recent, _t("Checking…"));
        await this.recordingFailure(recent, () => this.handle(recent.code, destination));
    }

    /** @private */
    async recordingFailure(scan, work) {
        this.hasAnswered = false;
        try {
            await work();
        } catch (error) {
            this.describe(scan, _t("Something went wrong. Scan again."));
            this.signal(scan, "error");
            throw error;
        }
    }

    /** @private */
    async handle(code, destination) {
        const taken = await this.giveToScreen(code, destination.handlers);
        if (taken === NOTHING_CHANGED) {
            if (!this.hasAnswered) {
                this.describe(this.currentScan, _t("Nothing changed. Scan again."));
            }
        } else if (taken !== false) {
            if (!this.hasAnswered) {
                this.notification.add(taken || this.scanTitle, {
                    title: taken && this.scanTitle,
                    type: "info",
                });
                this.describe(this.currentScan, taken || _t("Used on this screen."));
                this.signal(this.currentScan, "good");
            }
        } else if (!destination.takesScans) {
            this.warn(_t("This window doesn't take scans. Close it, then scan again."));
        } else {
            this.offer(await this.orm.call("direct.scanner", "find", [code]));
        }
    }

    /** @private */
    async giveToScreen(code, handlers) {
        for (const { handler, arrival } of handlers) {
            if (!this.screenHandlers.has(handler)) {
                if (handler.onlyFocused && arrival) {
                    this.warn(_t("You moved on before Odoo found that code. Scan again."));
                    return NOTHING_CHANGED;
                }
                continue;
            }
            const result = await handler.onScan(code, arrival);
            if (result === NOTHING_CHANGED) {
                return result;
            }
            if (result !== false) {
                return typeof result === "string" ? result : "";
            }
        }
        return false;
    }

    /** @private */
    handlersInOrder() {
        const active = this.ui.activeElement();
        const onScreen = [...this.screenHandlers].filter(({ element }) =>
            active.contains(element())
        );
        const focusedField = onScreen.findLast(
            ({ element, onlyFocused }) => onlyFocused && element().contains(document.activeElement)
        );
        const screen = onScreen.findLast(({ onlyFocused }) => !onlyFocused);
        return [focusedField, screen].filter(Boolean);
    }

    findForField(resModel, code, domain) {
        return this.orm.call("direct.scanner", "find_for_field", [resModel, code, domain]);
    }

    warn(message) {
        this.hasAnswered = true;
        this.describe(this.currentScan, message);
        this.signal(this.currentScan, "error");
        this.notification.add(message, { title: this.scanTitle, type: "warning" });
    }

    /**
     * @param {string} question
     * @param {{ label: string, isMain?: boolean, outcome?: string, onChoose: () => any }[]} choices
     */
    ask(question, choices) {
        this.hasAnswered = true;
        const scan = this.currentScan;
        this.describe(scan, question);
        let isAnswered = false;
        const close = this.notification.add(question, {
            title: this.scanTitle,
            type: "info",
            className: "o_direct_scanner_question",
            sticky: true,
            buttons: choices.map(({ label, isMain, outcome, onChoose }) => ({
                name: label,
                primary: Boolean(isMain),
                onClick: () => {
                    if (isAnswered) {
                        return;
                    }
                    isAnswered = true;
                    close();
                    return this.whileBusy(
                        () => this.choose(scan, label, outcome, onChoose),
                        () => {}
                    );
                },
            })),
        });
        this.closeQuestion = close;
    }

    /** @private */
    async choose(scan, label, outcome, onChoose) {
        this.currentScan = scan;
        await this.recordingFailure(scan, onChoose);
        if (!this.hasAnswered) {
            this.describe(scan, outcome || _t("Chose %s.", label));
            this.signal(scan, "good");
        }
    }

    /** @private */
    offer(matches) {
        if (!matches.length) {
            this.warn(_t("Odoo doesn't know this code."));
            return;
        }
        const [first, ...others] = matches;
        const open = ({ label, action }) => ({
            label,
            outcome: _t("Opened %s.", label),
            onChoose: () => this.action.doAction(action),
        });
        if (others.length) {
            this.ask(
                _t("This code matches more than one record. Which one do you want?"),
                matches.map(open)
            );
            return;
        }
        const main = { ...open(first), label: _t("Open"), isMain: true };
        this.ask(_t("Open %s?", first.label), [main, ...(first.related || []).map(open)]);
    }
}

services.add(DirectScannerPlugin);

/**
 * @param {() => HTMLElement | null} element
 * @param {(code: string, arrival: any) => Promise<string | boolean | void> | string | boolean | void} onScan
 * @param {{ onlyFocused?: boolean, atArrival?: () => any }} [options]
 */
export function useDirectScan(element, onScan, { onlyFocused = false, atArrival } = {}) {
    if (!canUseDirectScanner()) {
        return;
    }
    const scanner = usePlugin(DirectScannerPlugin);
    let stop;
    onMounted(() => {
        stop = scanner.addScreenHandler({ element, onScan, onlyFocused, atArrival });
    });
    onWillUnmount(() => stop?.());
}
