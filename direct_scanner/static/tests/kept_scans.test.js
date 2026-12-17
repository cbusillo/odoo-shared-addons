import { Component, signal, usePlugin, xml } from "@odoo/owl";
import { animationFrame, beforeEach, expect, globals, queryAll, queryAllTexts, test } from "@odoo/hoot";
import {
    DirectScannerPlugin,
    HOLD_FOR_REVIEW,
    useDirectScan,
} from "@direct_scanner/direct_scanner_plugin";
import { ScanFeedback } from "@direct_scanner/scan_feedback";
import { SCAN_DATABASE } from "@direct_scanner/scan_log";
import {
    contains,
    getService,
    mountWithCleanup,
    onRpc,
    patchWithCleanup,
} from "@web/../tests/web_test_helpers";
import { user } from "@web/core/user";
import { session } from "@web/session";
import { WebClient } from "@web/webclient/webclient";
import { FakeScanner, honeywellReport, useFakeHid } from "./fake_scanner";

const BUTTON = ".o_menu_systray .o_direct_scanner";
const PANEL = ".o_direct_scanner_panel";
const HELD = `${PANEL} .o_direct_scanner_held li`;
const BADGE = `${BUTTON} .o_direct_scanner_held_count`;
const heldCodes = () => queryAllTexts(`${HELD} code`);
const heldReasons = () => queryAllTexts(`${HELD} .o_direct_scanner_outcome`);
const recentOutcomes = () => queryAllTexts(`${PANEL} .o_direct_scanner_recent li .o_direct_scanner_outcome`);

beforeEach(() => {
    onRpc("direct.scanner", "setup_guides", () => []);
    onRpc("direct.scanner", "find", ({ args }) => {
        expect.step(`find ${args[0]}`);
        return [];
    });
});

/** A screen that counts PART codes, holds a SAVE that arrives while Odoo is away, and passes on the rest. */
class ScanBox extends Component {
    static template = xml`<div t-ref="this.root" class="scan-box"/>`;
    root = signal.ref();

    setup() {
        useDirectScan(this.root, (code, arrival, { isAway }) => {
            expect.step(`screen ${code}${isAway ? " away" : ""}`);
            if (code.startsWith("PART")) {
                return `${code} counted`;
            }
            return code === "SAVE" && isAway ? HOLD_FOR_REVIEW : false;
        });
    }
}

async function openOdoo(options = {}) {
    const scanner = new FakeScanner();
    const browser = useFakeHid({ allowed: [scanner], keepsScans: true, ...options });
    await mountWithCleanup(WebClient);
    await animationFrame();
    return { scanner, ...browser };
}

async function settle() {
    for (let frame = 0; frame < 3; frame++) {
        await animationFrame();
    }
}

async function scanAndSettle(scanner, code) {
    scanner.scan(code);
    await settle();
}

function realDelay(ms = 10) {
    return new Promise((resolve) => globals.setTimeout(resolve, ms));
}

function request(idbRequest) {
    return new Promise((resolve, reject) => {
        idbRequest.onsuccess = () => resolve(idbRequest.result);
        idbRequest.onerror = () => reject(idbRequest.error);
    });
}

const owner = () => `${session.db}:${user.userId}`;

async function readSaved() {
    const database = await request(indexedDB.open(SCAN_DATABASE));
    try {
        if (!database.objectStoreNames.contains("scans")) {
            return [];
        }
        const store = database.transaction("scans").objectStore("scans");
        const records = await request(store.index("owner").getAll(owner()));
        return records.sort((a, b) => a.sequence - b.sequence).map(({ code, state }) => `${code} ${state}`);
    } finally {
        database.close();
    }
}

/** What this computer kept for the test's user, once the writes settle on the expected list. */
async function savedScans(expected) {
    let saved = [];
    for (let attempt = 0; attempt < 50; attempt++) {
        saved = await readSaved();
        if (JSON.stringify(saved) === JSON.stringify(expected)) {
            break;
        }
        await realDelay();
    }
    return saved;
}

async function saveEarlier(records) {
    const request_ = indexedDB.open(SCAN_DATABASE, 1);
    request_.onupgradeneeded = () => {
        request_.result.createObjectStore("scans", { keyPath: "id" }).createIndex("owner", "owner");
    };
    const database = await request(request_);
    const transaction = database.transaction("scans", "readwrite");
    for (const record of records) {
        transaction.objectStore("scans").put(record);
    }
    await new Promise((resolve) => (transaction.oncomplete = resolve));
    database.close();
}

test("a scan made behind another window still reaches the screen it was meant for", async () => {
    const { scanner, focus } = await openOdoo();
    await mountWithCleanup(ScanBox);
    focus.inOdoo = false;
    window.dispatchEvent(new Event("blur"));
    await scanAndSettle(scanner, "PART-1");
    expect.verifySteps(["screen PART-1 away"]);
    expect(".o_notification:contains(another window)").toHaveCount(0);
});

test("a window losing focus mid-scan no longer cuts the scan off", async () => {
    const { scanner, focus } = await openOdoo();
    await mountWithCleanup(ScanBox);
    scanner.send(honeywellReport("PART-", { continued: true }));
    focus.inOdoo = false;
    window.dispatchEvent(new Event("blur"));
    scanner.send(honeywellReport("TAIL"));
    await settle();
    expect.verifySteps(["screen PART-TAIL away"]);
});

test("a whole scan that arrives while Odoo is busy is kept and used in its turn", async () => {
    const { scanner } = await openOdoo();
    await mountWithCleanup(ScanBox);
    getService("ui").block();
    await scanAndSettle(scanner, "PART-1");
    getService("ui").unblock();
    expect.verifySteps(["screen PART-1 away"]);
    expect(".o_notification:contains(still working)").toHaveCount(0);
});

test("a scan made away that the screen can't use waits for staff, then runs when they choose", async () => {
    const { scanner, focus } = await openOdoo();
    await mountWithCleanup(ScanBox);
    focus.inOdoo = false;
    await scanAndSettle(scanner, "1G07C02");
    await scanAndSettle(scanner, "SAVE");
    expect.verifySteps(["screen 1G07C02 away", "screen SAVE away"]);
    expect(BADGE).toHaveText("2");
    focus.inOdoo = true;
    await contains(BUTTON).click();
    expect(heldCodes()).toEqual(["1G07C02", "SAVE"]);
    expect(heldReasons()[0]).toMatch(/didn't look this code up/);
    expect(heldReasons()[1]).toMatch(/couldn't use this scan yet/);
    await contains(`${PANEL} .o_direct_scanner_use_all`).click();
    await settle();
    expect.verifySteps(["screen 1G07C02", "find 1G07C02", "screen SAVE", "find SAVE"]);
    expect(BADGE).toHaveCount(0);
});

test("a held scan can be dismissed, and is never used", async () => {
    const { scanner, focus } = await openOdoo();
    await mountWithCleanup(ScanBox);
    focus.inOdoo = false;
    await scanAndSettle(scanner, "SAVE");
    focus.inOdoo = true;
    expect.verifySteps(["screen SAVE away"]);
    await contains(BUTTON).click();
    await contains(`${PANEL} .o_direct_scanner_dismiss`).click();
    expect(BADGE).toHaveCount(0);
    expect(recentOutcomes()).toEqual(["Dismissed. Not used."]);
    expect(await savedScans(["SAVE dismissed"])).toEqual(["SAVE dismissed"]);
    expect.verifySteps([]);
});

test("a held scan runs once, however often Use here is clicked", async () => {
    const { scanner, focus } = await openOdoo();
    await mountWithCleanup(ScanBox);
    focus.inOdoo = false;
    await scanAndSettle(scanner, "SAVE");
    focus.inOdoo = true;
    expect.verifySteps(["screen SAVE away"]);
    await contains(BUTTON).click();
    const [use] = queryAll(`${PANEL} .o_direct_scanner_use`);
    use.click();
    use.click();
    await settle();
    expect.verifySteps(["screen SAVE", "find SAVE"]);
});

test("a question that a newer scan closes before anyone answers is held, not lost", async () => {
    const shelf = (label) => ({ label, action: { type: "ir.actions.act_window_close" } });
    onRpc("direct.scanner", "find", ({ args }) => {
        expect.step(`find ${args[0]}`);
        return [shelf("shelf A"), shelf("shelf B")];
    });
    const { scanner } = await openOdoo();
    await mountWithCleanup(ScanBox);
    await scanAndSettle(scanner, "TWOWAY");
    expect(".o_direct_scanner_question").toHaveCount(1);
    await scanAndSettle(scanner, "PART-1");
    expect.verifySteps(["screen TWOWAY", "find TWOWAY", "screen PART-1"]);
    expect(".o_direct_scanner_question").toHaveCount(0);
    expect(BADGE).toHaveText("1");
    await contains(BUTTON).click();
    expect(heldCodes()).toEqual(["TWOWAY"]);
});

test("with two tabs open, only the tab that receives scans takes them, until staff move it here", async () => {
    useFakeHid({ keepsScans: true });
    const { promise: otherTabCloses, resolve: closeOtherTab } = Promise.withResolvers();
    navigator.locks
        .request(`direct_scanner_receiver:${owner()}`, () => otherTabCloses)
        .catch((error) => expect.step(`other tab lost it: ${error.name}`));
    const { scanner } = await openOdoo({ db: session.db });
    await mountWithCleanup(ScanBox);
    await realDelay();
    await settle();
    await scanAndSettle(scanner, "PART-1");
    expect.verifySteps([]);
    await contains(BUTTON).click();
    expect(`${PANEL} .o_direct_scanner_elsewhere`).toHaveCount(1);
    await contains(`${PANEL} .o_direct_scanner_receive_here`).click();
    await realDelay();
    await settle();
    expect.verifySteps(["other tab lost it: AbortError"]);
    await scanAndSettle(scanner, "PART-2");
    expect.verifySteps(["screen PART-2"]);
    closeOtherTab();
});

test("a scan whose screen changed while it was scanning is held, not given to the new screen", async () => {
    const { scanner } = await openOdoo();
    const showing = signal(true);
    class Host extends Component {
        static components = { ScanBox };
        static template = xml`<ScanBox t-if="this.showing()"/>`;
        showing = showing;
    }
    await mountWithCleanup(Host);
    scanner.send(honeywellReport("PART-", { continued: true }));
    showing.set(false);
    await animationFrame();
    scanner.send(honeywellReport("TAIL"));
    await settle();
    expect.verifySteps([]);
    expect(BADGE).toHaveText("1");
    await contains(BUTTON).click();
    expect(heldCodes()).toEqual(["PART-TAIL"]);
    expect(heldReasons()).toEqual([
        "The screen changed while this was scanning. Check it, then use or dismiss it.",
    ]);
});

test("a scan waiting for a slow screen is held when that screen closes, never looked up elsewhere", async () => {
    const { scanner } = await openOdoo();
    const { promise: slow, resolve: finish } = Promise.withResolvers();
    const showing = signal(true);
    class SlowBox extends Component {
        static template = xml`<div t-ref="this.root"/>`;
        root = signal.ref();

        setup() {
            useDirectScan(this.root, async (code) => {
                expect.step(`slow ${code}`);
                await slow;
                return true;
            });
        }
    }
    class Host extends Component {
        static components = { SlowBox };
        static template = xml`<SlowBox t-if="this.showing()"/>`;
        showing = showing;
    }
    await mountWithCleanup(Host);
    await scanAndSettle(scanner, "ONE");
    await scanAndSettle(scanner, "TWO");
    showing.set(false);
    await animationFrame();
    finish();
    await settle();
    expect.verifySteps(["slow ONE"]);
    expect(BADGE).toHaveText("1");
});

test("a screen's own step taken in turn runs between the scans around it, in arrival order", async () => {
    const { scanner } = await openOdoo({ keepsScans: false });
    const { promise: slow, resolve: finish } = Promise.withResolvers();
    let box;
    class OrderedBox extends Component {
        static template = xml`<div t-ref="this.root"/>`;
        root = signal.ref();

        setup() {
            box = this;
            this.scanner = usePlugin(DirectScannerPlugin);
            useDirectScan(this.root, async (code) => {
                expect.step(`scan ${code}`);
                if (code === "FIRST") {
                    await slow;
                }
                return true;
            });
        }
    }
    await mountWithCleanup(OrderedBox);
    await scanAndSettle(scanner, "FIRST");
    const undone = box.scanner.inTurn(() => expect.step("undo"));
    await scanAndSettle(scanner, "SECOND");
    expect.verifySteps(["scan FIRST"]);
    finish();
    await undone;
    await settle();
    expect.verifySteps(["undo", "scan SECOND"]);
});

test("every scan is written to this computer as it arrives, even while the lookup before it waits", async () => {
    const { promise: lookup, resolve: answer } = Promise.withResolvers();
    onRpc("direct.scanner", "find", () => lookup);
    const { scanner } = await openOdoo();
    await mountWithCleanup(ScanBox);
    await scanAndSettle(scanner, "1G07C02");
    await scanAndSettle(scanner, "PART-1");
    expect(await savedScans(["1G07C02 waiting", "PART-1 waiting"])).toEqual([
        "1G07C02 waiting",
        "PART-1 waiting",
    ]);
    answer([]);
    await settle();
    expect(await savedScans(["1G07C02 used", "PART-1 used"])).toEqual(["1G07C02 used", "PART-1 used"]);
    expect.verifySteps(["screen 1G07C02", "screen PART-1"]);
});

test("each scan is written with strict durability", async () => {
    const durabilities = [];
    const { transaction } = IDBDatabase.prototype;
    patchWithCleanup(IDBDatabase.prototype, {
        transaction(stores, mode, options) {
            if (mode === "readwrite") {
                durabilities.push(options?.durability);
            }
            return transaction.call(this, stores, mode, options);
        },
    });
    const { scanner } = await openOdoo();
    await mountWithCleanup(ScanBox);
    await scanAndSettle(scanner, "PART-1");
    expect(await savedScans(["PART-1 used"])).toEqual(["PART-1 used"]);
    expect.verifySteps(["screen PART-1"]);
    expect(durabilities.length).toBeGreaterThan(0);
    expect(durabilities.every((durability) => durability === "strict")).toBe(true);
});

test("when this computer can't keep scans, a used scan sounds an error and the panel says why", async () => {
    patchWithCleanup(console, { warn: () => {} });
    patchWithCleanup(ScanFeedback.prototype, { play: (kind) => expect.step(`odoo ${kind}`) });
    patchWithCleanup(indexedDB, {
        open() {
            throw new DOMException("Storage is off", "UnknownError");
        },
    });
    const { scanner } = await openOdoo();
    await mountWithCleanup(ScanBox);
    await scanAndSettle(scanner, "PART-1");
    await realDelay();
    await settle();
    expect.verifySteps(["screen PART-1", "odoo error"]);
    await contains(BUTTON).click();
    expect(`${PANEL} .o_direct_scanner_problem`).toHaveText(/couldn't keep the scans/);
});

test("after a reload, a scan a closed page left unfinished comes back to check, for the same user only", async () => {
    useFakeHid({ keepsScans: true });
    const at = luxon.DateTime.now().toISO();
    const mine = owner();
    const { promise: liveTabCloses, resolve: closeLiveTab } = Promise.withResolvers();
    await new Promise((resolve) =>
        navigator.locks.request("direct_scanner_page:live", () => {
            resolve();
            return liveTabCloses;
        })
    );
    const saved = (id, sequence, code, state, values = {}) => ({
        id: `${session.db}-${id}`,
        owner: mine,
        page: "closed",
        sequence,
        code,
        state,
        outcome: "",
        at,
        ...values,
    });
    await saveEarlier([
        saved("a", 1, "PART-1", "used"),
        saved("b", 2, "PART-2", "waiting"),
        saved("c", 3, "PART-LIVE", "waiting", { page: "live" }),
        saved("d", 4, "SOMEONE", "waiting", { owner: `${session.db}:999` }),
        saved("e", 5, "ELSEWHERE", "waiting", { owner: `other_${session.db}:${user.userId}` }),
    ]);
    const { scanner } = await openOdoo({ db: session.db });
    await mountWithCleanup(ScanBox);
    await realDelay();
    await settle();
    expect(BADGE).toHaveText("1");
    await contains(BUTTON).click();
    expect(heldCodes()).toEqual(["PART-2"]);
    expect(heldReasons()[0]).toMatch(/can't tell whether it counted/);
    expect(queryAllTexts(`${PANEL} .o_direct_scanner_recent code`)).toEqual(["PART-LIVE", "PART-1"]);
    await contains(`${PANEL} .o_direct_scanner_use`).click();
    await settle();
    expect.verifySteps(["screen PART-2"]);
    await scanAndSettle(scanner, "PART-3");
    expect.verifySteps(["screen PART-3"]);
    const expected = ["PART-1 used", "PART-2 used", "PART-LIVE waiting", "PART-3 used"];
    expect(await savedScans(expected)).toEqual(expected);
    closeLiveTab();
});
