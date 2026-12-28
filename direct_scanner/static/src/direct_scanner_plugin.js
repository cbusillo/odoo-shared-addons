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
import {
    BARCODE_SCANNER_PAGE,
    REFUSED,
    ScanAssembler,
    beepReport,
    findErrorBeep,
    findHoneywellCommand,
    findScanLayout,
    readHoneywellReply,
} from "./scan_report";
import { HoneywellFirmware } from "./honeywell_firmware";

const { DateTime } = luxon;

const HONEYWELL = 0x0c2e;
const FIRMWARE_RECHECK_MS = 300000;
const SCANNER_STATION_KEY = "direct_scanner.station";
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

/** @typedef {string | boolean | typeof NOTHING_CHANGED | void} ScanResult */
const IGNORED_IN_BACKGROUND = _t("Ignored, because another window was in front.");

export function canUseDirectScanner() {
    return Boolean(session.direct_scanner_enabled && navigator.hid);
}

const SCANNER_FOCUS_LOCK = "direct_scanner.focus";
const BACKGROUND_SCANNER_LOCK = "direct_scanner.background";
const IGNORED_SCANS_KEY = "direct_scanner.ignored_scans";

function scannerLockName(device) {
    return `${BACKGROUND_SCANNER_LOCK}.${device.vendorId}.${device.productId}`;
}

class ScannerTabFeedback {
    constructor(showWarning) {
        this.showWarning = showWarning;
        this.locks = navigator.locks;
        this.backgroundTurns = Promise.resolve();
        this.backgroundLocks = new Map();
    }

    hold(name, acquired) {
        const controller = new AbortController();
        const { promise, resolve } = Promise.withResolvers();
        void this.locks.request(name, { signal: controller.signal }, () => {
            if (!controller.signal.aborted) {
                acquired();
            }
            return promise;
        }).catch((error) => {
            if (error.name !== "AbortError") {
                this.disable();
            }
        });
        return () => {
            controller.abort();
            resolve();
        };
    }

    updateFocus(isFocused) {
        if (!this.locks || this.suspended) {
            return;
        }
        if (!isFocused) {
            this.releaseFocus?.();
            this.releaseFocus = null;
        } else {
            this.releaseFocus ??= this.hold(SCANNER_FOCUS_LOCK, () => {
                const count = Number(localStorage.getItem(IGNORED_SCANS_KEY)) || 0;
                if (count) {
                    localStorage.removeItem(IGNORED_SCANS_KEY);
                    this.showWarning(count);
                }
            });
        }
    }

    updateDevices(devices) {
        if (!this.locks || this.suspended) {
            return;
        }
        const lockNames = new Set(devices.filter((device) => device.opened).map(scannerLockName));
        for (const [name, owner] of this.backgroundLocks) {
            if (!lockNames.has(name)) {
                owner.release();
                this.backgroundLocks.delete(name);
            }
        }
        for (const name of lockNames) {
            if (!this.backgroundLocks.has(name)) {
                const owner = { acquired: false };
                owner.release = this.hold(name, () => {
                    owner.acquired = true;
                });
                this.backgroundLocks.set(name, owner);
            }
        }
    }

    suspend() {
        this.suspended = true;
        this.releaseFocus?.();
        this.releaseFocus = null;
        for (const owner of this.backgroundLocks.values()) {
            owner.release();
        }
        this.backgroundLocks.clear();
    }

    disable() {
        this.suspend();
        this.locks = null;
    }

    refuseInBackground(device, report) {
        if (!this.locks) {
            report(true);
            return;
        }
        const name = scannerLockName(device);
        const owner = this.backgroundLocks.get(name);
        if (!owner?.acquired) {
            return;
        }
        this.backgroundTurns = this.backgroundTurns.then(async () => {
            if (owner !== this.backgroundLocks.get(name)) {
                return;
            }
            try {
                await this.locks.request(SCANNER_FOCUS_LOCK, { ifAvailable: true }, (lock) => {
                    if (lock && owner === this.backgroundLocks.get(name)) {
                        const count = Number(localStorage.getItem(IGNORED_SCANS_KEY)) || 0;
                        localStorage.setItem(IGNORED_SCANS_KEY, String(count + 1));
                        report(false, count);
                    }
                });
            } catch {
                if (owner === this.backgroundLocks.get(name)) {
                    this.disable();
                    report(true);
                }
            }
        });
    }
}

class ScannerConnection {
    constructor(device, layout, onReport) {
        this.device = device;
        this.assembler = new ScanAssembler(layout);
        const honeywell = device.vendorId === HONEYWELL;
        const razz = honeywell && findHoneywellCommand(device.collections, ":*:BEPEMN.");
        if (razz) {
            this.firmware = new HoneywellFirmware(device, layout);
        }
        const standardBeep = razz ? null : findErrorBeep(device.collections);
        this.errorBeep =
            razz || (standardBeep && {
                reportId: standardBeep.reportId,
                data: beepReport(standardBeep),
            });
        this.listener = ({ reportId, data, timeStamp }) => {
            if (reportId !== layout.reportId) {
                return;
            }
            if (this.firmware ? this.firmware.consume(data) : honeywell && readHoneywellReply(layout, data)) {
                return;
            }
            onReport(data, timeStamp);
        };
    }

    async start() {
        this.device.addEventListener("inputreport", this.listener);
        if (!this.device.opened) {
            await this.device.open();
        }
        if (this.device.vendorId === HONEYWELL) {
            await this.askHoneywellToUseHidPos();
        }
    }

    stop() {
        this.device.removeEventListener("inputreport", this.listener);
        this.firmware?.cancel();
    }

    async beepError() {
        if (!this.errorBeep) {
            return;
        }
        try {
            await this.device.sendReport(this.errorBeep.reportId, this.errorBeep.data);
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
    firmwareReadings = signal([]);
    firmwareStation = signal(null);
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
    ignoredScans = 0;
    /** @private */
    closeIgnoredWarning = null;
    /** @private */
    tabFeedback;

    setup() {
        if (!canUseDirectScanner()) {
            return;
        }
        this.tabFeedback = new ScannerTabFeedback((count) => {
            this.ignoredScans += count;
            this.showIgnoredScans();
        });
        const suspend = () => {
            this.tabFeedback.suspend();
            this.interruptScans(REFUSED.background);
        };
        const resume = () => {
            this.tabFeedback.suspended = false;
            this.updateTabFeedback();
            this.tabFeedback.updateDevices(this.scanners());
        };
        useListener(window, "pagehide", suspend);
        useListener(window, "pageshow", resume);
        useListener(document, "freeze", suspend);
        useListener(document, "resume", resume);
        useListener(document, "visibilitychange", () => this.onBlur());
        useListener(document, "focusin", () => this.updateTabFeedback());
        useListener(navigator.hid, "connect", ({ device }) => this.open(device));
        useListener(navigator.hid, "disconnect", ({ device }) => this.onDisconnect(device));
        useListener(window, "blur", () => this.onBlur());
        useListener(window, "focus", () => this.onFocus());
        onWillDestroy(() => {
            this.tabFeedback.suspend();
            for (const connection of this.connections.values()) {
                connection.stop();
            }
        });
        this.updateTabFeedback();
        this.reconnect();
    }

    /** @private */
    updateTabFeedback(isFocused = document.hasFocus()) {
        this.tabFeedback.updateFocus(isFocused && !document.hidden);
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

    async scannerToForget() {
        const devices = await navigator.hid.getDevices();
        const connected = this.scanners();
        return (
            devices.find((device) => connected.includes(device)) ||
            devices.find((device) =>
                device.collections.some(({ usagePage }) => usagePage === BARCODE_SCANNER_PAGE)
            )
        );
    }

    async forgetDevice(device) {
        try {
            await device.forget();
        } catch (error) {
            console.warn("The barcode scanner could not be forgotten", error);
            this.notification.add(_t("The browser couldn't forget this scanner."), {
                type: "warning",
            });
            return false;
        }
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
    open(device) {
        const current = this.connections.get(device);
        if (current) {
            return current.opened;
        }
        const layout = findScanLayout(device.collections);
        if (!layout) {
            return false;
        }
        const connection = new ScannerConnection(device, layout, (data, timeStamp) =>
            this.onReport(connection, data, timeStamp)
        );
        this.connections.set(device, connection);
        connection.opened = this.start(connection);
        return connection.opened;
    }

    /** @private */
    async start(connection) {
        const { device } = connection;
        try {
            await connection.start();
        } catch (error) {
            console.warn("The barcode scanner could not be opened", error);
            this.drop(connection);
        }
        const isCurrent = this.connections.get(device) === connection;
        connection.isReady = isCurrent;
        if (isCurrent) {
            this.scanners.set([...this.scanners(), device]);
            this.tabFeedback.updateDevices(this.scanners());
            if (connection.firmware) {
                this.refreshFirmwareReadings();
                void this.checkFirmware(connection);
            }
        }
        return isCurrent;
    }

    /** @private */
    drop(connection) {
        connection.stop();
        if (this.connections.get(connection.device) === connection) {
            this.connections.delete(connection.device);
            this.refreshFirmwareReadings();
        }
    }

    refreshFirmwareReadings() {
        this.firmwareReadings.set(
            [...this.connections.values()]
                .filter(({ isReady, firmware }) => isReady && firmware)
                .flatMap(({ firmware }) =>
                    Object.entries(firmware.readings).map(([kind, reading]) => ({ kind, ...reading }))
                )
        );
    }

    async checkFirmware(connection) {
        const { device, firmware } = connection;
        if (firmware.checking) {
            return;
        }
        const kinds = Object.keys(firmware.readings).filter(
            (kind) => (firmware.nextCheck[kind] ?? 0) <= Date.now()
        );
        firmware.checking = true;
        try {
            for (const kind of kinds) {
                if (this.connections.get(device) !== connection) {
                    return;
                }
                try {
                    const reading = await firmware.query(kind);
                    if (this.connections.get(device) !== connection) {
                        return;
                    }
                    if (reading?.serial && await this.recordFirmware(device, reading)) {
                        if (kind === "device") {
                            delete firmware.readings.device;
                            if (reading.kind === "base") {
                                firmware.readings.scanner = null;
                                kinds.push("scanner");
                            }
                        }
                        firmware.readings[reading.kind] = reading;
                        firmware.nextCheck[reading.kind] = reading.kind === "base"
                            ? Infinity
                            : Date.now() + FIRMWARE_RECHECK_MS;
                        this.refreshFirmwareReadings();
                        continue;
                    }
                } catch (error) {
                    console.warn("Scanner firmware check failed", error);
                }
                if (this.connections.get(device) !== connection) {
                    return;
                }
                firmware.nextCheck[kind] = firmware.nextCheck[kind] === undefined
                    ? 0
                    : Date.now() + FIRMWARE_RECHECK_MS;
            }
        } finally {
            firmware.checking = false;
        }
    }

    async recordFirmware(device, reading) {
        const station = localStorage.getItem(SCANNER_STATION_KEY) || crypto.randomUUID();
        localStorage.setItem(SCANNER_STATION_KEY, station);
        this.firmwareStation.set(station.slice(0, 13));
        const args = [device.productId, station, reading];
        let result = await this.orm.call("direct.scanner", "record_firmware", args);
        if (result.status === "retry") {
            result = await this.orm.call("direct.scanner", "record_firmware", args);
        }
        Object.assign(reading, result);
        return result.status !== "retry";
    }

    /** @private */
    onDisconnect(device) {
        const connection = this.connections.get(device);
        if (!connection) {
            return;
        }
        this.forget(connection);
        this.notification.add(_t("Scanner disconnected."), { type: "warning" });
    }

    /** @private */
    forget(connection) {
        const { device } = connection;
        this.drop(connection);
        this.scanners.set(this.scanners().filter((scanner) => scanner !== device));
        this.tabFeedback.updateDevices(this.scanners());
        if (!this.scanners().length) {
            this.testScan?.finish({ status: "cancelled" });
        }
    }

    /** @private */
    onFocus() {
        this.updateTabFeedback();
        if (!this.closeIgnoredWarning) {
            this.showIgnoredScans();
        }
        return this.reopenClosed();
    }

    /** @private */
    showIgnoredScans() {
        const count = this.ignoredScans;
        if (!count) {
            return;
        }
        this.closeIgnoredWarning?.();
        this.closeIgnoredWarning = this.notification.add(
            count === 1
                ? _t("Odoo ignored 1 scan while this window was out of focus. Scan it again here.")
                : _t(
                      "Odoo ignored %s scans while this window was out of focus. Scan them again here.",
                      count
                  )
        );
    }

    /** @private */
    onBlur() {
        this.updateTabFeedback();
        if (!document.hasFocus() || document.hidden) {
            this.ignoredScans = 0;
            this.closeIgnoredWarning?.();
            this.closeIgnoredWarning = null;
            this.interruptScans(REFUSED.background);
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
        if (!document.hasFocus() || document.hidden) {
            return REFUSED.background;
        }
        return this.ui.isBlocked() ? REFUSED.busy : null;
    }

    /** @private */
    async onReport(connection, data, timeStamp) {
        const refusal = this.refusal;
        this.tabFeedback.updateFocus(refusal !== REFUSED.background);
        const scan = connection.assembler.add(data, refusal, timeStamp);
        if (!scan) {
            return;
        }
        if (scan.code && connection.firmware) {
            void this.checkFirmware(connection);
        }
        const isForTest = !refusal && ![REFUSED.busy, REFUSED.background].includes(scan.refused);
        if (this.testScan && isForTest) {
            this.takeTestScan(connection, scan);
            return;
        }
        if (scan.code) {
            const destination = this.destination();
            const recent = this.remember(connection, scan.code, _t("Waiting for the scan before it…"));
            await this.whileBusy(() => this.accept(recent, destination), destination.closeQuestion);
            return;
        }
        if (refusal === REFUSED.background) {
            this.tabFeedback.refuseInBackground(connection.device, (countInThisTab, ignoredBefore = this.ignoredScans) => {
                this.remember(connection, "", IGNORED_IN_BACKGROUND);
                this.ignoredScans += Number(countInThisTab);
                if (countInThisTab && document.hasFocus()) {
                    this.showIgnoredScans();
                }
                if (!ignoredBefore) {
                    this.beepError(connection);
                }
            });
            return;
        }
        const message = this.refusalMessage(scan);
        this.remember(connection, "", message);
        if (scan.refused === REFUSED.background) {
            this.ignoredScans++;
            this.showIgnoredScans();
        } else {
            this.notification.add(message);
        }
        this.beepError(connection);
    }

    /** @private */
    beepError(connection) {
        const isOpen = connection && this.connections.get(connection.device) === connection;
        if (isOpen) {
            void connection.beepError();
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
        this.remember(connection, scan.code || "", outcome);
        if (!scan.code) {
            this.beepError(connection);
        }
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
            this.beepError(scan?.connection);
            throw error;
        }
    }

    /** @private */
    async handle(code, destination) {
        const taken = await this.giveToScreen(code, destination.handlers);
        if (taken === NOTHING_CHANGED) {
            if (!this.hasAnswered) {
                this.warn(_t("Nothing changed. Scan again."));
            }
        } else if (taken !== false) {
            if (!this.hasAnswered) {
                this.describe(this.currentScan, taken || _t("Used on this screen."));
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
        this.beepError(this.currentScan?.connection);
        this.notification.add(message, { title: this.scanTitle, type: "warning" });
    }

    /**
     * @param {string} question
     * @param {{ label: string, isMain?: boolean, outcome?: string, onChoose: () => any }[]} choices
     */
    ask(question, choices, { isOffer = false } = {}) {
        this.hasAnswered = true;
        const scan = this.currentScan;
        this.describe(scan, question);
        let isAnswered = false;
        const dismiss = () => {
            isAnswered = true;
            close();
        };
        const buttons = choices.map(({ label, isMain, outcome, onChoose }) => ({
            name: label,
            primary: Boolean(isMain),
            onClick: () => {
                if (isAnswered) {
                    return;
                }
                dismiss();
                return this.whileBusy(
                    () => this.choose(scan, label, outcome, onChoose),
                    () => {}
                );
            },
        }));
        if (isOffer) {
            buttons.push({ name: _t("Cancel"), onClick: dismiss });
        }
        const close = this.notification.add(question, {
            title: this.scanTitle,
            type: "info",
            className: isOffer
                ? "o_direct_scanner_question o_direct_scanner_offer"
                : "o_direct_scanner_question",
            sticky: true,
            buttons,
        });
        this.closeQuestion = close;
    }

    /** @private */
    async choose(scan, label, outcome, onChoose) {
        this.currentScan = scan;
        await this.recordingFailure(scan, onChoose);
        if (!this.hasAnswered) {
            this.describe(scan, outcome || _t("Chose %s.", label));
        }
    }

    /** @private */
    offer(matches) {
        if (!matches.length) {
            this.warn(_t("Odoo doesn't know this code. Check the label and scan again."));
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
                matches.map(open),
                { isOffer: true }
            );
            return;
        }
        const main = { ...open(first), label: _t("Open"), isMain: true };
        this.ask(_t("Open %s?", first.label), [main, ...(first.related || []).map(open)], {
            isOffer: true,
        });
    }
}

services.add(DirectScannerPlugin);

/**
 * @param {() => HTMLElement | null} element
 * @param {(code: string, arrival: any) => Promise<ScanResult> | ScanResult} onScan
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
