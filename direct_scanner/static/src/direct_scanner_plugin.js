import {
    Plugin,
    computed,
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
import { user } from "@web/core/user";
import { session } from "@web/session";
import { ActionPlugin } from "@web/webclient/actions/action_plugin";
import { ScanFeedback } from "./scan_feedback";
import { SCAN_STATE, ScanLog, holdLock } from "./scan_log";
import {
    BARCODE_SCANNER_PAGE,
    REFUSED,
    ScanAssembler,
    beepReport,
    findBeepLayout,
    findScanLayout,
} from "./scan_report";

const HONEYWELL = 0x0c2e;
const HONEYWELL_OUTPUT_REPORT = 254;
const HONEYWELL_HID_POS = 1;

const REFUSAL_MESSAGES = {
    [REFUSED.busy]: _t("Odoo was still working on the last scan. Scan this one again."),
    [REFUSED.cutOff]: _t("That scan was cut off. Scan again."),
    [REFUSED.unreadable]: _t("Odoo couldn't read that scan. Scan again."),
};
export const NOTHING_CHANGED = Symbol("nothing changed");
/** A screen returns this when it can't use a scan now without saving or opening something. */
export const HOLD_FOR_REVIEW = Symbol("hold for review");
const IGNORED_IN_BACKGROUND = _t("Ignored, because another window was in front.");
const NOT_LOOKED_UP = _t(
    "Odoo was behind another window or busy, so it didn't look this code up. Check it, then use or dismiss it."
);

export function canUseDirectScanner() {
    return Boolean(session.direct_scanner_enabled && navigator.hid);
}

/** The setting that keeps every whole scan, whatever window is in front. */
export function keepsEveryScan() {
    return Boolean(session.direct_scanner_keeps_scans);
}

function isStillOpen({ arrival }) {
    return arrival?.isStillOpen?.() !== false;
}

function isSameScreen(first, second) {
    const screens = ({ handlers }) => handlers.map(({ handler }) => handler);
    const [one, other] = [screens(first), screens(second)];
    return (
        first.takesScans === second.takesScans &&
        one.length === other.length &&
        one.every((handler, index) => handler === other[index]) &&
        first.handlers.every(isStillOpen)
    );
}

class ScannerConnection {
    constructor(device, layout, onReport) {
        this.device = device;
        this.assembler = new ScanAssembler(layout);
        this.beeps = findBeepLayout(device.collections);
        this.listener = ({ reportId, data, timeStamp }) => {
            if (reportId === layout.reportId) {
                onReport(data, timeStamp);
            }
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
    }

    /** @param {"good" | "error"} kind */
    async beep(kind) {
        const beep = this.beeps[kind];
        if (!beep) {
            return;
        }
        try {
            await this.device.sendReport(beep.reportId, beepReport(beep));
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
    log = new ScanLog(
        canUseDirectScanner() && keepsEveryScan() ? { owner: `${session.db}:${user.userId}` } : {}
    );
    heldScans = computed(() =>
        this.log
            .entries()
            .filter(({ state }) => state === SCAN_STATE.review)
            .reverse()
    );
    /** @type {import("@odoo/owl").Signal<{ reads: import("@odoo/owl").Signal<object[]> } | null>} */
    test = signal(null);
    /** Whether this tab receives the scanner's scans. With Keep every scan, only one tab does. */
    isReceiver = signal(true);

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
    feedback = new ScanFeedback();
    /** @private */
    closeHeldNotice = null;

    setup() {
        if (!canUseDirectScanner()) {
            return;
        }
        useListener(navigator.hid, "connect", ({ device }) => this.open(device));
        useListener(navigator.hid, "disconnect", ({ device }) => this.onDisconnect(device));
        useListener(window, "blur", () => this.onBlur());
        useListener(window, "focus", () => this.reopenClosed());
        onWillDestroy(() => {
            for (const connection of this.connections.values()) {
                connection.stop();
            }
            this.log.close();
            this.receiverLock?.release();
        });
        if (keepsEveryScan() && navigator.locks) {
            this.receive({ ifAvailable: true });
        }
        this.reconnect();
    }

    /**
     * Makes this tab the one that receives scans. Every tab keeps scans behind other windows, so only
     * the tab holding this lock may take them; another tab takes over only when staff choose it.
     *
     * @private
     */
    receive(options) {
        this.isReceiver.set(false);
        this.receiverLock?.release();
        const lock = holdLock(`direct_scanner_receiver:${this.log.owner}`, options);
        this.receiverLock = lock;
        lock.isHeld.then((isHeld) => this.receiverLock === lock && this.isReceiver.set(isHeld));
        lock.lost.then(() => this.receiverLock === lock && this.isReceiver.set(false));
        return lock.isHeld;
    }

    /** Takes the scanner over from the tab that receives its scans now. */
    receiveHere() {
        this.interruptScans(REFUSED.busy);
        return this.receive({ steal: true });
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
        }
        return isCurrent;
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
        this.forget(connection);
        this.notification.add(_t("Scanner disconnected."), { type: "warning" });
    }

    /** @private */
    forget(connection) {
        const { device } = connection;
        this.drop(connection);
        this.scanners.set(this.scanners().filter((scanner) => scanner !== device));
    }

    /** @private */
    onBlur() {
        if (!document.hasFocus() && !keepsEveryScan() && !this.test()) {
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
        if (keepsEveryScan() || this.test()) {
            return null;
        }
        if (!document.hasFocus()) {
            return REFUSED.background;
        }
        return this.ui.isBlocked() ? REFUSED.busy : null;
    }

    /** @private */
    onReport(connection, data, timeStamp) {
        if (!this.isReceiver()) {
            return;
        }
        if (keepsEveryScan() && connection.assembler.isIdle) {
            // The scan is meant for what was open when it started.
            connection.target = this.destination();
        }
        const scan = connection.assembler.add(data, this.refusal, timeStamp);
        if (!scan) {
            return;
        }
        const { target } = connection;
        connection.target = null;
        if (this.test()) {
            this.takeTestScan(connection, scan);
            return;
        }
        if (scan.code) {
            this.take(connection, scan.code, target);
            return;
        }
        const message = REFUSAL_MESSAGES[scan.refused];
        const recent = this.remember(connection, "", this.refusalMessage(scan), SCAN_STATE.refused);
        if (message && document.hasFocus()) {
            this.notification.add(message, { type: "warning" });
            this.signal(recent, "error");
        }
    }

    /**
     * Records a whole scan and reserves its turn at once, before any lookup.
     *
     * @private
     */
    async take(connection, code, target) {
        const recent = this.remember(connection, code, _t("Waiting for the scan before it…"));
        const now = this.destination();
        if (!keepsEveryScan()) {
            await this.whileBusy(() => this.accept(recent, now), now.closeQuestion);
            return;
        }
        if (!target || !isSameScreen(target, now)) {
            this.hold(recent, _t("The screen changed while this was scanning. Check it, then use or dismiss it."));
            return;
        }
        const destination = { ...target, isAway: now.isAway };
        await this.whileBusy(() => this.accept(recent, destination), destination.closeQuestion);
    }

    /**
     * @private
     * @param {"good" | "error"} kind
     */
    signal(scan, kind) {
        if (kind === "good" && this.log.isDurable) {
            // Counted means kept on this computer, so the good signal waits for the write.
            this.log.saved(scan).then((isSaved) => this.play(scan, isSaved ? "good" : "error"));
            return;
        }
        this.play(scan, kind);
    }

    /** @private */
    play(scan, kind) {
        this.feedback.play(kind);
        const connection = scan?.connection;
        if (connection && this.connections.get(connection.device) === connection) {
            connection.beep(kind);
        }
    }

    /**
     * Starts a test that takes every scan until it stops. Nothing scanned during it is used.
     *
     * @returns {{ reads: import("@odoo/owl").Signal<object[]>, stop: () => void }}
     */
    startTest() {
        this.test()?.stop();
        this.interruptScans(REFUSED.busy);
        const test = {
            reads: signal([]),
            stop: () => {
                if (this.test() === test) {
                    this.test.set(null);
                    this.interruptScans(REFUSED.busy);
                }
            },
        };
        this.test.set(test);
        return test;
    }

    /** @private */
    takeTestScan(connection, scan) {
        const outcome = scan.code
            ? _t("Test scan: arrived straight to Odoo.")
            : this.refusalMessage(scan);
        const read = this.remember(connection, scan.code || "", outcome, SCAN_STATE.test);
        this.signal(read, scan.code ? "good" : "error");
        const { reads } = this.test();
        reads.set([{ ...read, isGood: Boolean(scan.code) }, ...reads()]);
    }

    refusalMessage({ refused }) {
        return REFUSAL_MESSAGES[refused] || IGNORED_IN_BACKGROUND;
    }

    /** @private */
    remember(connection, code, outcome, state = SCAN_STATE.waiting) {
        return this.log.add({ connection, code, outcome, state });
    }

    /** @private */
    describe(scan, outcome, state = SCAN_STATE.used) {
        return this.log.update(scan, { outcome, state });
    }

    /**
     * Runs work in the scans' own order: after every scan already received, before any later one.
     * A screen that takes scans uses it for its own steps, such as Undo, so they never pass a scan.
     *
     * @template T
     * @param {() => T | Promise<T>} work
     * @returns {Promise<T>}
     */
    inTurn(work) {
        return this.whileBusy(work, () => {});
    }

    /**
     * Keeps a whole scan for staff to check, instead of using it now.
     *
     * @private
     */
    hold(scan, reason) {
        this.describe(scan, reason, SCAN_STATE.review);
        this.signal(scan, "error");
        this.closeHeldNotice ||= this.notification.add(
            _t("Open the scanner button at the top to check them."),
            {
                title: _t("Scans are waiting for you"),
                type: "warning",
                sticky: true,
                onClose: () => {
                    this.closeHeldNotice = null;
                },
            }
        );
    }

    /** @private */
    holdCurrent(reason) {
        this.hasAnswered = true;
        this.hold(this.currentScan, reason);
    }

    /** @private */
    isHeld(scan) {
        return this.log.entries().some(({ id, state }) => id === scan.id && state === SCAN_STATE.review);
    }

    /** Uses a held scan on what is open now, after every scan already waiting. */
    useHeld(scan) {
        if (!this.isHeld(scan)) {
            return;
        }
        this.describe(scan, _t("Waiting for the scan before it…"), SCAN_STATE.waiting);
        const destination = this.destination();
        return this.whileBusy(() => this.accept(scan, destination), destination.closeQuestion);
    }

    /** Uses every held scan, oldest first. */
    useAllHeld() {
        return Promise.all(this.heldScans().map((scan) => this.useHeld(scan)));
    }

    dismissHeld(scan) {
        if (!this.isHeld(scan)) {
            return;
        }
        this.describe(scan, _t("Dismissed. Not used."), SCAN_STATE.dismissed);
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
    destination() {
        return {
            handlers: this.handlersInOrder().map((handler) => ({
                handler,
                arrival: handler.atArrival?.(),
            })),
            takesScans: this.ui.activeElement() === document,
            isAway: !document.hasFocus() || this.ui.isBlocked(),
            closeQuestion: this.closeQuestion,
        };
    }

    /** @private */
    async accept(recent, destination) {
        this.scanTitle = _t("Scanned %s", recent.code);
        this.currentScan = recent;
        this.describe(recent, _t("Checking…"), SCAN_STATE.waiting);
        await this.recordingFailure(recent, () => this.handle(recent.code, destination));
    }

    /** @private */
    async recordingFailure(scan, work) {
        this.hasAnswered = false;
        try {
            await work();
        } catch (error) {
            if (keepsEveryScan()) {
                this.hold(scan, _t("Something went wrong while Odoo used this scan. Check it, then use or dismiss it."));
            } else {
                this.describe(scan, _t("Something went wrong. Scan again."));
                this.signal(scan, "error");
            }
            throw error;
        }
    }

    /** @private */
    async handle(code, destination) {
        const isKept = keepsEveryScan();
        const taken = await this.giveToScreen(code, destination, isKept);
        if (taken === HOLD_FOR_REVIEW) {
            this.holdCurrent(_t("The screen couldn't use this scan yet. Check it, then use or dismiss it."));
        } else if (taken === NOTHING_CHANGED && isKept && !this.hasAnswered) {
            this.holdCurrent(_t("The screen didn't use this scan. Check it, then use or dismiss it."));
        } else if (taken === NOTHING_CHANGED) {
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
        } else if (isKept && !destination.takesScans) {
            this.holdCurrent(_t("A window was open in Odoo. Close it, then use this scan."));
        } else if (!destination.takesScans) {
            this.warn(_t("This window doesn't take scans. Close it, then scan again."));
        } else if (isKept && destination.isAway) {
            this.holdCurrent(NOT_LOOKED_UP);
        } else {
            this.offer(await this.orm.call("direct.scanner", "find", [code]));
        }
    }

    /** @private */
    async giveToScreen(code, { handlers, isAway }, isKept) {
        for (const { handler, arrival } of handlers) {
            if (!this.screenHandlers.has(handler)) {
                if (isKept && (arrival || !handler.onlyFocused)) {
                    this.holdCurrent(_t("You moved on before Odoo used this scan. Check it, then use or dismiss it."));
                    return NOTHING_CHANGED;
                }
                if (handler.onlyFocused && arrival) {
                    this.warn(_t("You moved on before Odoo found that code. Scan again."));
                    return NOTHING_CHANGED;
                }
                continue;
            }
            if (isKept && !isStillOpen({ arrival })) {
                this.holdCurrent(_t("You moved on before Odoo used this scan. Check it, then use or dismiss it."));
                return NOTHING_CHANGED;
            }
            const result = await handler.onScan(code, arrival, { isAway });
            if (result === NOTHING_CHANGED || result === HOLD_FOR_REVIEW) {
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

    get isTesting() {
        return Boolean(this.test());
    }

    /**
     * @param {string} question
     * @param {{ label: string, isMain?: boolean, outcome?: string, onChoose: () => any }[]} choices
     */
    ask(question, choices) {
        this.hasAnswered = true;
        const scan = this.currentScan;
        const isKept = keepsEveryScan();
        this.describe(scan, question, isKept ? SCAN_STATE.waiting : SCAN_STATE.used);
        let isAnswered = false;
        const close = this.notification.add(question, {
            title: this.scanTitle,
            type: "info",
            className: "o_direct_scanner_question",
            sticky: true,
            onClose: () => {
                if (isKept && !isAnswered) {
                    this.hold(scan, _t("Its question closed before anyone answered. Check it, then use or dismiss it."));
                }
            },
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
 * @param {(code: string, arrival: any, context: { isAway: boolean }) => Promise<string | boolean | symbol | void> | string | boolean | symbol | void} onScan
 *   `isAway` is true when the scan arrived while Odoo was behind another window or busy: use it only in
 *   ways that save and open nothing, or return `HOLD_FOR_REVIEW`.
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
