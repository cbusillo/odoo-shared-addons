import { defineMailModels } from "@mail/../tests/mail_test_helpers";
import { Component, signal, xml } from "@odoo/owl";
import {
    advanceTime,
    animationFrame,
    press,
    beforeEach,
    expect,
    queryAll,
    queryAllTexts,
    test,
    waitFor,
} from "@odoo/hoot";
import { NOTHING_CHANGED, TEST_SCAN_WAIT_MS, useDirectScan } from "@direct_scanner/direct_scanner_plugin";
import {
    contains,
    getService,
    mockService,
    mountWithCleanup,
    onRpc,
    patchWithCleanup,
} from "@web/../tests/web_test_helpers";
import { Dialog } from "@web/core/dialog/dialog";
import { patch } from "@web/core/utils/patch";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { WebClient } from "@web/webclient/webclient";
import { NO_SWITCH_OFFER_KEY } from "@direct_scanner/scanner_systray";
import { FakeScanner, honeywellReply, honeywellReport, useFakeHid } from "./fake_scanner";

const BUTTON = ".o_menu_systray .o_direct_scanner";
const CONNECTED = `${BUTTON}.o_direct_scanner_connected`;
const SHELF = { label: "shelf 1G07C02", action: { type: "ir.actions.client", tag: "shelf" } };

const PANEL = ".o_direct_scanner_panel";
const step = (name) => ({ id: name, name, image: "data:," });
const GUIDE = {
    id: 1,
    name: "Voyager",
    is_company_model: true,
    usb_vendor_id: null,
    usb_product_id: null,
    supports_hid_pos: true,
    direct: [step("HID POS mode"), step("Presentation Mode")],
    keyboard: [step("Keyboard mode")],
};

defineMailModels();

beforeEach(() => {
    localStorage.removeItem("direct_scanner.model_id");
    localStorage.removeItem(NO_SWITCH_OFFER_KEY);
    onRpc("direct.scanner", "setup_guides", () => []);
});

async function connectFromPanel() {
    if (!queryAll(PANEL).length) {
        await contains(BUTTON).click();
    }
    await contains(`${PANEL} button:contains(Connect scanner)`).click();
    await animationFrame();
}

async function openOdoo({ scanner = new FakeScanner(), ...options } = {}) {
    const browser = useFakeHid({ allowed: [scanner], ...options });
    await mountWithCleanup(WebClient);
    await animationFrame();
    return { scanner, ...browser };
}

function answerWith(...matches) {
    onRpc("direct.scanner", "find", ({ args }) => {
        expect.step(args[0]);
        return matches;
    });
}

test("with the setting off, Odoo never touches the browser's device access", async () => {
    const { hid } = useFakeHid({ enabled: false });
    patchWithCleanup(hid, { getDevices: () => expect.step("getDevices") });
    await mountWithCleanup(WebClient);
    await animationFrame();
    expect(BUTTON).toHaveCount(0);
    expect.verifySteps([]);
});

test("an allowed scanner reconnects by itself, and the status follows the plug", async () => {
    const { hid, scanner } = await openOdoo();
    expect(CONNECTED).toHaveCount(1);
    await contains(BUTTON).click();
    expect(`${PANEL} .fw-bold`).toHaveText(`Connected: ${scanner.productName} (0c2e:1234)`);
    hid.notify("disconnect", scanner);
    await animationFrame();
    expect(BUTTON).toHaveCount(1);
    expect(CONNECTED).toHaveCount(0);
    hid.notify("connect", scanner);
    await animationFrame();
    await animationFrame();
    expect(CONNECTED).toHaveCount(1);
});

test("Forget scanner asks first, then revokes this site's grant and clears its status", async () => {
    const { scanner, hid } = await openOdoo();
    const forget = scanner.forget.bind(scanner);
    patchWithCleanup(scanner, {
        async forget() {
            expect.step("forget");
            hid.allowed = [];
            await forget();
        },
    });
    const forgetButton = `${PANEL} .o_direct_scanner_forget`;
    const confirmButton = ".modal-footer button:contains(Forget scanner)";
    await contains(BUTTON).click();
    await contains(forgetButton).click();
    expect(".modal-body").toHaveText(/Forget Voyager 1472g .* for this site/);
    await contains(".modal-footer button:contains(Cancel)").click();
    expect.verifySteps([]);
    expect(scanner.opened).toBe(true);

    if (!queryAll(PANEL).length) {
        await contains(BUTTON).click();
    }
    await contains(forgetButton).click();
    await contains(confirmButton).click();
    await animationFrame();
    expect.verifySteps(["forget"]);
    expect(scanner.opened).toBe(false);
    expect(CONNECTED).toHaveCount(0);
    window.dispatchEvent(new Event("focus"));
    await animationFrame();
    expect(scanner.opened).toBe(false);
    expect(await hid.getDevices()).toEqual([]);

    patchWithCleanup(hid, {
        async requestDevice() {
            expect.step("request permission again");
            return [];
        },
    });
    if (queryAll(PANEL).length) {
        await contains(BUTTON).click();
    }
    await connectFromPanel();
    expect.verifySteps(["request permission again"]);
});

test("Forget scanner can undo a grant made to a barcode scanner Odoo cannot read", async () => {
    const scanner = new FakeScanner();
    scanner.collections[0].inputReports = [];
    const unrelated = new FakeScanner();
    unrelated.collections = [{ usagePage: 1, usage: 0 }];
    await openOdoo({ allowed: [unrelated, scanner] });
    expect(CONNECTED).toHaveCount(0);
    patchWithCleanup(scanner, { forget: () => expect.step("forget barcode scanner") });
    await contains(BUTTON).click();
    await contains(`${PANEL} .o_direct_scanner_forget`).click();
    await contains(".modal-footer button:contains(Forget scanner)").click();
    await animationFrame();
    expect.verifySteps(["forget barcode scanner"]);
});

test("staff choose the scanner once from the button", async () => {
    const { hid } = await openOdoo({ allowed: [] });
    await connectFromPanel();
    expect(".o_notification").toHaveCount(1);
    expect(CONNECTED).toHaveCount(0);
    hid.choices = [new FakeScanner()];
    await connectFromPanel();
    expect(CONNECTED).toHaveCount(1);
});

test("a scanner the browser refuses to open stays disconnected until it opens", async () => {
    patchWithCleanup(console, { warn: () => {} });
    const { hid } = await openOdoo({ allowed: [] });
    const scanner = new FakeScanner();
    const { open } = scanner;
    scanner.open = async () => {
        throw new DOMException("Failed to open the device.", "NotAllowedError");
    };
    hid.choices = [scanner];
    await connectFromPanel();
    expect(".o_notification").toHaveCount(1);
    expect(CONNECTED).toHaveCount(0);
    scanner.open = open;
    await connectFromPanel();
    expect(CONNECTED).toHaveCount(1);
});

test("the connected panel shows one group of scanner codes at a time", async () => {
    const guide = {
        ...GUIDE,
        direct: [...GUIDE.direct, step("Slow down repeat reads"), step("Presentation mode off")],
    };
    onRpc("direct.scanner", "setup_guides", () => [guide]);
    const { hid, scanner } = await openOdoo({ allowed: [] });
    await contains(BUTTON).click();
    const captions = (panel) => queryAllTexts(`${panel} figcaption`);
    expect(captions(PANEL)).toEqual(guide.direct.map((code, index) => `${index + 1}. ${code.name}`));
    hid.notify("connect", scanner);
    await animationFrame();
    await animationFrame();
    expect(CONNECTED).toHaveCount(1);
    expect(captions(PANEL)).toEqual(guide.direct.map((code, index) => `${index + 1}. ${code.name}`));
    await contains(BUTTON).click();
    await contains(BUTTON).click();
    const keyboard = `${PANEL} .o_direct_scanner_keyboard_codes`;
    const settings = `${PANEL} .o_direct_scanner_settings_codes`;
    await waitFor(`${keyboard} summary:visible`);
    expect(keyboard).toBeVisible();
    expect(settings).toBeVisible();
    expect(`${keyboard}[open], ${settings}[open]`).toHaveCount(0);
    expect(`${PANEL} .o_direct_scanner_test`).toBeVisible();
    await contains(`${keyboard} summary`).click();
    expect(captions(keyboard)).toEqual(guide.keyboard.map((code, index) => `${index + 1}. ${code.name}`));
    await contains(`${settings} summary`).click();
    expect(`${keyboard}[open]`).toHaveCount(0);
    expect(captions(settings)).toEqual(guide.direct.map(({ name }) => name));
    await contains(`${keyboard} summary`).click();
    expect(`${settings}[open]`).toHaveCount(0);
    expect(`${keyboard}[open]`).toHaveCount(1);
    hid.notify("disconnect", scanner);
    await animationFrame();
    expect(`${keyboard}[open]`).toHaveCount(1);
    expect(captions(keyboard)).toEqual(guide.keyboard.map((code, index) => `${index + 1}. ${code.name}`));
});

test("a company with two scanner models chooses whose codes to show", async () => {
    const other = {
        ...GUIDE,
        id: 2,
        name: "Other",
        direct: [step("Other mode")],
    };
    onRpc("direct.scanner", "setup_guides", () => [GUIDE, other]);
    await openOdoo({ allowed: [] });
    await contains(BUTTON).click();
    expect(`${PANEL} figure`).toHaveCount(2);
    const card = `${PANEL} a.o_direct_scanner_card`;
    expect(card).toHaveAttribute("href", "/report/pdf/direct_scanner.setup_card/1");
    await contains(`${PANEL} select`).select("2");
    expect(queryAllTexts(`${PANEL} figcaption`)).toEqual(["1. Other mode"]);
    expect(card).toHaveAttribute("href", "/report/pdf/direct_scanner.setup_card/2");
});

function guide(id, name, values = {}) {
    return { ...GUIDE, id, name, direct: [step(`${name} mode`)], ...values };
}

const chosenSteps = () => queryAllTexts(`${PANEL} figcaption:not(details:not([open]) figcaption)`);

test("the company's models come first, and every other model follows for an unknown scanner", async () => {
    onRpc("direct.scanner", "setup_guides", () => [
        guide(1, "Default"),
        guide(2, "Second"),
        guide(3, "Elsewhere", { is_company_model: false }),
    ]);
    await openOdoo({ allowed: [] });
    await contains(BUTTON).click();
    expect(chosenSteps()).toEqual(["1. Default mode"]);
    expect(queryAllTexts(`${PANEL} select > option`)).toEqual(["Default", "Second"]);
    expect(queryAllTexts(`${PANEL} optgroup option`)).toEqual(["Elsewhere"]);
});

test("a connected scanner picks its own model by USB ID, before a maker-wide match", async () => {
    const scanner = new FakeScanner();
    onRpc("direct.scanner", "setup_guides", () => [
        guide(1, "Default"),
        guide(2, "Same maker", { usb_vendor_id: scanner.vendorId }),
        guide(3, "Exact", {
            is_company_model: false,
            usb_vendor_id: scanner.vendorId,
            usb_product_id: scanner.productId,
            keyboard: [step("Exact keyboard")],
        }),
    ]);
    useFakeHid({ allowed: [scanner] });
    await mountWithCleanup(WebClient);
    await animationFrame();
    await contains(BUTTON).click();
    await contains(`${PANEL} .o_direct_scanner_keyboard_codes summary`).click();
    expect(chosenSteps()).toEqual(["1. Exact keyboard"]);
});

test("a maker-wide model beats the browser's last choice once its scanner is connected", async () => {
    const scanner = new FakeScanner();
    onRpc("direct.scanner", "setup_guides", () => [
        guide(1, "Default"),
        guide(2, "Remembered", { keyboard: [step("Remembered keyboard")] }),
        guide(3, "Other maker", {
            usb_vendor_id: scanner.vendorId + 1,
            usb_product_id: scanner.productId,
        }),
        guide(4, "Maker", { usb_vendor_id: scanner.vendorId, keyboard: [step("Maker keyboard")] }),
    ]);
    localStorage.setItem("direct_scanner.model_id", "2");
    useFakeHid({ allowed: [scanner] });
    await mountWithCleanup(WebClient);
    await animationFrame();
    await contains(BUTTON).click();
    await contains(`${PANEL} .o_direct_scanner_keyboard_codes summary`).click();
    expect(chosenSteps()).toEqual(["1. Maker keyboard"]);
    expect(localStorage.getItem("direct_scanner.model_id")).toBe("4");
});

test("each browser remembers the model chosen last", async () => {
    onRpc("direct.scanner", "setup_guides", () => [guide(1, "Default"), guide(2, "Second")]);
    await openOdoo({ allowed: [] });
    await contains(BUTTON).click();
    await contains(`${PANEL} select`).select("2");
    await contains(BUTTON).click();
    await contains(BUTTON).click();
    expect(chosenSteps()).toEqual(["1. Second mode"]);
    expect(localStorage.getItem("direct_scanner.model_id")).toBe("2");
});

test("a model without HID POS shows no codes and is never picked for a connected scanner", async () => {
    const scanner = new FakeScanner();
    const typer = guide(2, "Typer", { supports_hid_pos: false, usb_vendor_id: scanner.vendorId });
    onRpc("direct.scanner", "setup_guides", () => [
        typer,
        guide(1, "Default", { usb_vendor_id: scanner.vendorId }),
    ]);
    useFakeHid({ allowed: [scanner] });
    await mountWithCleanup(WebClient);
    await animationFrame();
    await contains(BUTTON).click();
    await contains(`${PANEL} .o_direct_scanner_keyboard_codes summary`).click();
    expect(chosenSteps()).toEqual(["1. Keyboard mode"]);
    await contains(`${PANEL} select`).select("2");
    expect(`${PANEL} figure`).toHaveCount(0);
    expect(PANEL).toHaveText(/types like a keyboard/);
});

test("a browser without WebHID shows a hint, and never asks for scanner codes", async () => {
    onRpc("direct.scanner", "setup_guides", () => expect.step("setup_guides"));
    useFakeHid({ hasWebHid: false });
    await mountWithCleanup(WebClient);
    await animationFrame();
    await contains(BUTTON).click();
    expect(PANEL).toHaveText(/Use Chrome or Edge/);
    expect(`${PANEL} button`).toHaveCount(0);
    expect.verifySteps([]);
});

test("the code's own record is the main choice, and related documents follow it", async () => {
    const receipt = { label: "receipt WH/IN/1", action: { tag: "receipt" } };
    answerWith({ ...SHELF, related: [receipt] });
    mockService("action", { doAction: (action) => expect.step(action.tag) });
    const { scanner } = await openOdoo();
    scanner.scan("41941951");
    await animationFrame();
    await animationFrame();
    expect(queryAllTexts(".o_notification_buttons button")).toEqual([
        "Open",
        "receipt WH/IN/1",
        "Cancel",
    ]);
    expect(".o_notification_buttons .btn-primary").toHaveText("Open");
    await contains(".o_notification_buttons button:contains(receipt)").click();
    expect.verifySteps(["41941951", "receipt"]);
});

test("Odoo asks before opening a record and leaves typed text and the cursor alone", async () => {
    answerWith(SHELF);
    mockService("action", { doAction: (action) => expect.step(action.tag) });
    const { scanner } = await openOdoo();
    const note = document.createElement("textarea");
    note.value = "half a note";
    document.querySelector(".o_web_client, body").append(note);
    note.focus();
    scanner.scan("1G07C02");
    await animationFrame();
    await animationFrame();
    expect.verifySteps(["1G07C02"]);
    expect(".o_notification").toHaveText(new RegExp(SHELF.label));
    expect(note).toHaveValue("half a note");
    expect(note).toBeFocused();
    await contains(".o_notification .btn-primary").click();
    expect.verifySteps(["shelf"]);
    expect(".o_notification").toHaveCount(0);
    note.remove();
});

test("scan offers stack full-width choices below the match text and put Cancel last", async () => {
    const longLabel = "Replacement display assembly reserved for the front counter repair";
    const matches = [SHELF, { label: longLabel, action: { tag: "part" } }];
    onRpc("direct.scanner", "find", () => matches);
    mockService("action", { doAction: (action) => expect.step(action.tag) });
    const { scanner } = await openOdoo();
    scanner.scan("1G07C02");
    await animationFrame();
    await animationFrame();

    const offer = ".o_direct_scanner_offer";
    const content = `${offer} .o_notification_content`;
    const buttons = `${offer} .o_notification_buttons button`;
    expect(content).toHaveText(/1G07C02.*matches more than one record/);
    expect(queryAllTexts(buttons)).toEqual([SHELF.label, longLabel, "Cancel"]);
    const [message] = queryAll(content);
    const [first, second, cancel] = queryAll(buttons).map((button) =>
        button.getBoundingClientRect()
    );
    expect(first.top >= message.getBoundingClientRect().bottom).toBe(true);
    expect(second.top >= first.bottom && cancel.top >= second.bottom).toBe(true);
    const list = message.parentElement.getBoundingClientRect();
    for (const choice of [first, second, cancel]) {
        expect(choice.left).toBe(list.left);
        expect(choice.width).toBe(list.width);
    }

    await contains(`${offer} button:contains(Cancel)`).click();
    expect(offer).toHaveCount(0);
    expect.verifySteps([]);
});

test("two matches become a choice, and no match opens nothing", async () => {
    const matches = [SHELF, { label: "part 1G07C02", action: { tag: "part" } }];
    onRpc("direct.scanner", "find", ({ args }) => (args[0] === "1G07C02" ? matches : []));
    mockService("action", { doAction: (action) => expect.step(action.tag) });
    const { scanner } = await openOdoo();
    scanner.scan("1G07C02");
    await animationFrame();
    await animationFrame();
    expect(".o_notification_buttons button").toHaveCount(3);
    await contains(".o_notification_buttons button:contains(part)").click();
    expect.verifySteps(["part"]);
    scanner.scan("UNKNOWN");
    await animationFrame();
    await animationFrame();
    expect(".o_notification").toHaveCount(1);
    expect(".o_notification_buttons button").toHaveCount(0);
    expect.verifySteps([]);
});

test("a partial scan cut off by focus loss never reaches a screen or lookup", async () => {
    answerWith(SHELF);
    const { focus, scanner } = await openOdoo();
    focus.inOdoo = false;
    scanner.send(honeywellReport("HALF", { continued: true }));
    focus.inOdoo = true;
    window.dispatchEvent(new Event("focus"));
    scanner.send(honeywellReport("TAIL"));
    await animationFrame();
    expect(".o_notification").toHaveText(/ignored 1 scan.*Scan it again/);

    scanner.send(honeywellReport("HALF", { continued: true }));
    focus.inOdoo = false;
    window.dispatchEvent(new Event("blur"));
    focus.inOdoo = true;
    scanner.send(honeywellReport("TAIL"));
    await animationFrame();
    expect.verifySteps([]);

    scanner.scan("1G07C02");
    await animationFrame();
    expect.verifySteps(["1G07C02"]);
});

test("scans out of focus beep once, so a window beside the front one can't keep a scanner busy", async () => {
    const { focus, scanner } = await openOdoo({
        scanner: new FakeScanner({ canBeep: true, replies: true }),
    });
    answerWith();
    await mountWithCleanup(ScanBox);
    focus.inOdoo = false;
    window.dispatchEvent(new Event("blur"));
    scanner.scan("BACKGROUND1");
    scanner.scan("BACKGROUND2");
    expect(scanner.sent).toEqual([HONEYWELL_ERROR_BEEP]);
    await animationFrame();
    expect(".o_notification").toHaveCount(0);
    scanner.send(honeywellReport("BACKGROUND3", { continued: true }));

    focus.inOdoo = true;
    window.dispatchEvent(new Event("focus"));
    window.dispatchEvent(new Event("focus"));
    await animationFrame();
    expect(".o_notification").toHaveCount(1);
    expect(".o_notification").toHaveText(/ignored 2 scans.*Scan them again here/);
    scanner.send(honeywellReport("TAIL"));
    await animationFrame();
    expect(".o_notification").toHaveCount(1);
    expect(".o_notification").toHaveText(/ignored 3 scans.*Scan them again here/);
    expect(".o_notification").not.toHaveText(/BACKGROUND/);
    expect.verifySteps([]);

    scanner.send(honeywellReport("PA", { continued: true }));
    await scanAndSettle(scanner, "RT");
    expect.verifySteps(["screen PART"]);
    expect(scanner.sent).toEqual([HONEYWELL_ERROR_BEEP, HONEYWELL_ERROR_BEEP]);
    expect(".o_notification").toHaveCount(1);

    focus.inOdoo = false;
    window.dispatchEvent(new Event("blur"));
    scanner.scan("BACKGROUND4");
    await animationFrame();
    expect(scanner.sent).toHaveLength(3);
});

test("a scan during the last one's lookup waits its turn", async () => {
    const { promise: lookup, resolve: answer } = Promise.withResolvers();
    onRpc("direct.scanner", "find", ({ args }) => {
        expect.step(args[0]);
        return lookup;
    });
    const { scanner } = await openOdoo();
    scanner.scan("FIRST");
    await animationFrame();
    scanner.scan("SECOND");
    await animationFrame();
    expect(".o_notification").toHaveCount(0);
    expect.verifySteps(["FIRST"]);
    answer([]);
    await animationFrame();
    await animationFrame();
    expect.verifySteps(["SECOND"]);
});

test("ten scans 140 ms apart all count in order without success notifications", async () => {
    const { scanner } = await openOdoo();
    const counted = [];
    let working = 0;
    let mostAtOnce = 0;
    class SlowScreen extends Component {
        static template = xml`<div t-ref="this.root"/>`;
        root = signal.ref();

        setup() {
            useDirectScan(this.root, async (code) => {
                working++;
                mostAtOnce = Math.max(mostAtOnce, working);
                await new Promise((resolve) => setTimeout(resolve, 650));
                counted.push(code);
                working--;
                return `${code} counted`;
            });
        }
    }
    await mountWithCleanup(SlowScreen);
    const codes = Array.from({ length: 10 }, (_, index) => `PIECE-${index + 1}`);
    for (const code of codes) {
        scanner.scan(code);
        await advanceTime(140);
    }
    for (let left = codes.length; left; left--) {
        await advanceTime(650);
    }
    await animationFrame();
    expect(counted).toEqual(codes);
    expect(mostAtOnce).toBe(1);
    expect(".o_notification").toHaveCount(0);
});

test("a scan waiting its turn never goes to a screen opened after it arrived", async () => {
    answerWith();
    const { scanner } = await openOdoo();
    const { promise: slow, resolve: finish } = Promise.withResolvers();
    const screen = (name, wait) =>
        class extends Component {
            static template = xml`<div t-ref="this.root"/>`;
            root = signal.ref();

            setup() {
                useDirectScan(this.root, async (code) => {
                    expect.step(`${name} ${code}`);
                    await wait;
                    return true;
                });
            }
        };
    const First = screen("first", slow);
    const Second = screen("second", null);
    const showing = signal("first");
    class Host extends Component {
        static components = { First, Second };
        static template = xml`<First t-if="this.showing() === 'first'"/><Second t-else=""/>`;
        showing = showing;
    }
    await mountWithCleanup(Host);
    scanner.scan("ONE");
    await animationFrame();
    scanner.scan("TWO");
    await animationFrame();
    showing.set("second");
    await animationFrame();
    finish();
    await animationFrame();
    await animationFrame();
    expect.verifySteps(["first ONE", "TWO"]);
});

test("a question's answer runs once, however often it is clicked", async () => {
    onRpc("direct.scanner", "find", () => [SHELF, { ...SHELF, label: "shelf 1G07C03" }]);
    const opened = [];
    mockService("action", { doAction: (action) => opened.push(action) });
    const { scanner } = await openOdoo();
    scanner.scan("1G07C02");
    await animationFrame();
    await animationFrame();
    const [button] = queryAll(".o_direct_scanner_question .o_notification_buttons button");
    button.click();
    button.click();
    await animationFrame();
    await animationFrame();
    expect(opened).toHaveLength(1);
});

test("the last scans keep the order they arrived in while they wait", async () => {
    const { promise: lookup, resolve: answer } = Promise.withResolvers();
    onRpc("direct.scanner", "find", ({ args }) => (args[0] === "FIRST" ? lookup : []));
    const { scanner } = await openOdoo();
    scanner.scan("FIRST");
    await animationFrame();
    scanner.scan("SECOND");
    await animationFrame();
    answer([]);
    await animationFrame();
    await animationFrame();
    await animationFrame();
    await openLastScans();
    expect(recentCodes()).toEqual(["SECOND", "FIRST"]);
});

test("a scan that was waiting doesn't close the question the scan before it asked", async () => {
    const { promise: lookup, resolve: answer } = Promise.withResolvers();
    onRpc("direct.scanner", "find", ({ args }) => (args[0] === "1G07C02" ? lookup : []));
    const { scanner } = await openOdoo();
    scanner.scan("1G07C02");
    await animationFrame();
    scanner.scan("UNKNOWN");
    await animationFrame();
    answer([SHELF, { ...SHELF, label: "shelf 1G07C03" }]);
    await animationFrame();
    await animationFrame();
    await animationFrame();
    expect(".o_direct_scanner_question").toHaveCount(1);
    scanner.scan("UNKNOWN");
    await animationFrame();
    await animationFrame();
    expect(".o_direct_scanner_question").toHaveCount(0);
});

test("a scan box that does its work and returns nothing counts as used, like CM's Scan Parts", async () => {
    const { scanner } = await openOdoo();
    class ScanPartsBox extends Component {
        static template = xml`<input t-ref="this.input"/>`;
        input = signal.ref();

        setup() {
            useDirectScan(this.input, (code) => this.submitScan(code));
        }

        async submitScan(code) {
            await new Promise((resolve) => setTimeout(resolve, 10));
            expect.step(`counted ${code}`);
        }
    }
    await mountWithCleanup(ScanPartsBox);
    scanner.scan("PART");
    await advanceTime(10);
    await animationFrame();
    await animationFrame();
    expect.verifySteps(["counted PART"]);
    expect(".o_notification").toHaveCount(0);
    await openLastScans();
    expect(recentOutcomes()).toEqual(["Used on this screen."]);
});

test("a screen that refuses a scan without its own reason gets one warning and one bad beep", async () => {
    const { scanner } = await openOdoo({ scanner: new FakeScanner({ canBeep: true }) });
    class IdleScreen extends Component {
        static template = xml`<div t-ref="this.root"/>`;
        root = signal.ref();

        setup() {
            useDirectScan(this.root, () => NOTHING_CHANGED);
        }
    }
    await mountWithCleanup(IdleScreen);
    scanner.scan("PART");
    await animationFrame();
    await animationFrame();
    expect(".o_notification").toHaveCount(1);
    expect(".o_notification").toHaveText(/Nothing changed. Scan again/);
    expect(scanner.sent).toEqual([HONEYWELL_ERROR_BEEP]);
});

test("a scanner whose connection closed shows disconnected and reopens when Odoo gets focus", async () => {
    patchWithCleanup(console, { warn: () => {} });
    const { scanner } = await openOdoo();
    expect(CONNECTED).toHaveCount(1);
    const { open } = scanner;
    scanner.opened = false;
    scanner.open = async () => {
        throw new DOMException("Failed to open the device.", "InvalidStateError");
    };
    window.dispatchEvent(new Event("focus"));
    await animationFrame();
    await animationFrame();
    expect(CONNECTED).toHaveCount(0);
    scanner.open = open;
    window.dispatchEvent(new Event("focus"));
    await animationFrame();
    await animationFrame();
    expect(CONNECTED).toHaveCount(1);
});

test("a scanner still opening is left to finish when Odoo gets focus", async () => {
    const { hid } = await openOdoo({ allowed: [] });
    const scanner = new FakeScanner();
    const { promise: opening, resolve: opened } = Promise.withResolvers();
    scanner.open = async () => {
        await opening;
        scanner.opened = true;
    };
    hid.notify("connect", scanner);
    await animationFrame();
    window.dispatchEvent(new Event("focus"));
    await animationFrame();
    opened();
    await animationFrame();
    await animationFrame();
    expect(CONNECTED).toHaveCount(1);
});

test("unplugging mid-scan leaves nothing for the next connection", async () => {
    answerWith(SHELF);
    const { hid, scanner } = await openOdoo();
    scanner.send(honeywellReport("HALF", { continued: true }));
    hid.notify("disconnect", scanner);
    scanner.send(honeywellReport("TAIL"));
    hid.notify("connect", scanner);
    await animationFrame();
    const long = "A".repeat(56);
    scanner.send(honeywellReport(long, { continued: true }));
    scanner.send(honeywellReport("B"));
    await animationFrame();
    expect.verifySteps([`${long}B`]);
});

test("a second scanner's scan that ends while the first one's is used waits its turn", async () => {
    answerWith(SHELF);
    const second = new FakeScanner();
    const { scanner } = await openOdoo();
    navigator.hid.notify("connect", second);
    await animationFrame();
    second.send(honeywellReport("HALF", { continued: true }));
    scanner.scan("1G07C02");
    await animationFrame();
    await animationFrame();
    second.send(honeywellReport("TAIL"));
    await animationFrame();
    await animationFrame();
    expect.verifySteps(["1G07C02", "HALFTAIL"]);
});

class ScanBox extends Component {
    static template = xml`<div t-ref="this.root" class="scan-box"/>`;
    root = signal.ref();

    setup() {
        useDirectScan(this.root, (code) => {
            expect.step(`screen ${code}`);
            return code !== "ELSEWHERE";
        });
    }
}

class ScanDialog extends Component {
    static components = { Dialog, ScanBox };
    static template = xml`<Dialog title="'Scan'"><ScanBox/></Dialog>`;
}

test("the open screen gets the scan first, and a scan it can't use is looked up", async () => {
    answerWith(SHELF);
    const { scanner } = await openOdoo();
    await mountWithCleanup(ScanBox);
    scanner.scan("PART");
    await animationFrame();
    expect(".o_notification").toHaveCount(0);
    expect.verifySteps(["screen PART"]);
    scanner.scan("ELSEWHERE");
    await animationFrame();
    expect.verifySteps(["screen ELSEWHERE", "ELSEWHERE"]);
});

test("an open window that takes no scans keeps them from the screen behind it", async () => {
    answerWith(SHELF);
    const { scanner } = await openOdoo();
    await mountWithCleanup(ScanBox);
    getService("dialog").add(ConfirmationDialog, { body: "Waiting for an answer" });
    await animationFrame();
    scanner.scan("PART");
    await animationFrame();
    expect(".o_dialog").toHaveCount(1);
    expect(".o_notification").toHaveText(/PART/);
    expect.verifySteps([]);
});

test("a closed screen stops taking scans", async () => {
    answerWith(SHELF);
    const { scanner } = await openOdoo();
    const close = getService("dialog").add(ScanDialog);
    await animationFrame();
    scanner.scan("PART");
    await animationFrame();
    expect.verifySteps(["screen PART"]);
    await close();
    await animationFrame();
    scanner.scan("PART");
    await animationFrame();
    expect.verifySteps(["PART"]);
});

const LAST_SCANS = `${PANEL} .o_direct_scanner_recent`;
const RECENT = `${LAST_SCANS} li`;
const recentOutcomes = () => queryAllTexts(`${RECENT} .o_direct_scanner_outcome`);
const recentCodes = () => queryAllTexts(`${RECENT} code`);

async function openLastScans() {
    await contains(BUTTON).click();
    await contains(`${LAST_SCANS} summary`).click();
}

async function scanAndSettle(scanner, code) {
    scanner.scan(code);
    await animationFrame();
    await animationFrame();
}

test("the last scans show newest first, with what happened to each", async () => {
    onRpc("direct.scanner", "find", () => []);
    const { scanner } = await openOdoo();
    await mountWithCleanup(ScanBox);
    await scanAndSettle(scanner, "PART");
    await scanAndSettle(scanner, "ELSEWHERE");
    scanner.send(honeywellReport("UNREADABLE", { length: 60 }));
    await animationFrame();
    await contains(BUTTON).click();
    expect(`${PANEL} .o_direct_scanner_test + .o_direct_scanner_recent:not([open])`).toHaveCount(1);
    await contains(`${LAST_SCANS} summary`).click();
    expect(recentCodes()).toEqual(["ELSEWHERE", "PART"]);
    expect(recentOutcomes()).toEqual([
        "Odoo couldn't read that scan. Scan again.",
        "Odoo doesn't know this code. Check the label and scan again.",
        "Used on this screen.",
    ]);
    expect.verifySteps(["screen PART", "screen ELSEWHERE"]);
});

test("the last ten scans stay available to diagnose a disconnected scanner", async () => {
    onRpc("direct.scanner", "find", () => []);
    const { hid, scanner } = await openOdoo();
    for (let number = 1; number <= 11; number++) {
        await scanAndSettle(scanner, `CODE${number}`);
    }
    hid.notify("disconnect", scanner);
    await animationFrame();
    await openLastScans();
    expect(recentCodes()).toEqual(
        [11, 10, 9, 8, 7, 6, 5, 4, 3, 2].map((number) => `CODE${number}`)
    );
});

test("an answer chosen later updates its own scan, not the newest one", async () => {
    answerWith(SHELF);
    mockService("action", { doAction: () => {} });
    const { scanner, focus } = await openOdoo();
    await scanAndSettle(scanner, "1G07C02");
    focus.inOdoo = false;
    await scanAndSettle(scanner, "BACKGROUND");
    focus.inOdoo = true;
    await contains(".o_notification .btn-primary").click();
    await openLastScans();
    expect(recentCodes()).toEqual(["1G07C02"]);
    expect(recentOutcomes()).toEqual([
        "Ignored, because another window was in front.",
        "Opened shelf 1G07C02.",
    ]);
    expect.verifySteps(["1G07C02"]);
});

test("a lookup that fails is listed as failed, not left checking", async () => {
    expect.errors(1);
    onRpc("direct.scanner", "find", () => {
        throw new Error("Offline");
    });
    const { scanner } = await openOdoo();
    await scanAndSettle(scanner, "1G07C02");
    await openLastScans();
    expect(recentOutcomes()).toEqual(["Something went wrong. Scan again."]);
    expect.verifyErrors(["Offline"]);
});

const TEST_RESULT = `${PANEL} .o_direct_scanner_test_result`;

const TEST_BUTTON = `${PANEL} .o_direct_scanner_test`;

async function startTest() {
    await contains(BUTTON).click();
    await contains(TEST_BUTTON).click();
}

test("a test scan confirms the scanner sends straight to Odoo, and isn't used anywhere", async () => {
    answerWith(SHELF);
    const { scanner } = await openOdoo();
    await mountWithCleanup(ScanBox);
    await startTest();
    expect(TEST_BUTTON).toHaveAttribute("disabled");
    await scanAndSettle(scanner, "ANY CODE");
    expect(TEST_RESULT).toHaveText(/ANY CODE arrived straight to Odoo/);
    expect(TEST_RESULT).toHaveClass("text-success");
    await contains(`${LAST_SCANS} summary`).click();
    expect(recentCodes()).toEqual(["ANY CODE"]);
    expect(recentOutcomes()).toEqual(["Test scan: arrived straight to Odoo."]);
    expect(".o_notification").toHaveCount(0);
    expect.verifySteps([]);
    await scanAndSettle(scanner, "PART");
    expect.verifySteps(["screen PART"]);
});

test("a truncated report received out of focus does not complete Test scan", async () => {
    const { focus, scanner } = await openOdoo({ scanner: new FakeScanner({ canBeep: true }) });
    await startTest();
    focus.inOdoo = false;
    window.dispatchEvent(new Event("blur"));
    const report = honeywellReport("PART");
    scanner.send(new DataView(report.buffer, 0, report.byteLength - 1));
    await animationFrame();
    expect(TEST_RESULT).toHaveText("Scan any barcode now.");
    expect(scanner.sent).toEqual([HONEYWELL_ERROR_BEEP]);

    focus.inOdoo = true;
    window.dispatchEvent(new Event("focus"));
    await animationFrame();
    expect(".o_notification").toHaveCount(1);
    expect(".o_notification").toHaveText(/ignored 1 scan.*Scan it again/);
});

test("a test scan with nothing arriving points to the codes that send straight to Odoo", async () => {
    answerWith(SHELF);
    const { scanner } = await openOdoo();
    await startTest();
    await advanceTime(TEST_SCAN_WAIT_MS / 2);
    expect(TEST_RESULT).toHaveText("Scan any barcode now.");
    await advanceTime(TEST_SCAN_WAIT_MS / 2);
    await animationFrame();
    expect(TEST_RESULT).toHaveText(/Nothing arrived.*Send scans straight to Odoo/);
    expect(TEST_RESULT).toHaveClass("text-danger");
    await scanAndSettle(scanner, "1G07C02");
    expect.verifySteps(["1G07C02"]);
});

test("a scan cut off by the end of a test is dropped, not used", async () => {
    answerWith(SHELF);
    const { scanner } = await openOdoo();
    await startTest();
    scanner.send(honeywellReport("HALF", { continued: true }));
    await advanceTime(TEST_SCAN_WAIT_MS);
    scanner.send(honeywellReport("TAIL"));
    await animationFrame();
    await animationFrame();
    expect.verifySteps([]);
});

test("unplugging the scanner ends its test, so the next scan is used as usual", async () => {
    answerWith(SHELF);
    const { hid, scanner } = await openOdoo();
    await startTest();
    hid.notify("disconnect", scanner);
    await animationFrame();
    expect(TEST_RESULT).toHaveCount(0);
    hid.notify("connect", scanner);
    await animationFrame();
    await animationFrame();
    await scanAndSettle(scanner, "1G07C02");
    expect.verifySteps(["1G07C02"]);
});

const HONEYWELL_ERROR_BEEP = [4, [0x20]];

test("an unknown scan on another vendor's scanner uses the standard error bit", async () => {
    onRpc("direct.scanner", "find", () => []);
    const device = new FakeScanner({ canBeep: true, canRazz: true });
    device.vendorId = 0x1234;
    const { scanner } = await openOdoo({ scanner: device });
    await mountWithCleanup(ScanBox);
    await scanAndSettle(scanner, "PART");
    expect.verifySteps(["screen PART"]);
    expect(scanner.sent).toEqual([]);
    await scanAndSettle(scanner, "ELSEWHERE");
    expect.verifySteps(["screen ELSEWHERE"]);
    expect(".o_notification").toHaveCount(1);
    expect(".o_notification").toHaveText(/ELSEWHERE.*doesn't know this code.*scan again/is);
    expect(scanner.sent).toEqual([HONEYWELL_ERROR_BEEP]);
});

test("opening a record from a scan sends no host beep", async () => {
    answerWith(SHELF);
    mockService("action", { doAction: () => expect.step("opened") });
    const { scanner } = await openOdoo({ scanner: new FakeScanner({ canBeep: true }) });
    await scanAndSettle(scanner, "1G07C02");
    expect.verifySteps(["1G07C02"]);
    expect(scanner.sent).toEqual([]);
    await contains(".o_notification .btn-primary").click();
    expect.verifySteps(["opened"]);
    expect(scanner.sent).toEqual([]);
});

test("a scanner without a beep control still gives one unreadable-scan warning", async () => {
    const { scanner } = await openOdoo();
    scanner.send(honeywellReport("UNREADABLE", { length: 60 }));
    await animationFrame();
    expect(".o_notification").toHaveCount(1);
    expect(".o_notification").toHaveText(/couldn't read that scan/);
    expect(scanner.sent).toEqual([]);
});

test("a command-shaped direct read reaches only the opted-in screen without keyboard events", async () => {
    const { scanner } = await openOdoo();
    await mountWithCleanup(ScanBox);
    const onKeydown = () => expect.step("keydown");
    window.addEventListener("keydown", onKeydown, true);
    try {
        await scanAndSettle(scanner, "OCDSAVE");
        expect.verifySteps(["screen OCDSAVE"]);
    } finally {
        window.removeEventListener("keydown", onKeydown, true);
    }
});

async function openRepliesScanner() {
    const scanner = new FakeScanner({ canBeep: true, replies: true });
    useFakeHid({ allowed: [scanner] });
    await mountWithCleanup(WebClient);
    await animationFrame();
    await mountWithCleanup(ScanBox);
    return scanner;
}

// Found on a Honeywell base in HID POS mode: its reply to an error beep came
// back as a scan, was unknown, beeped again and looped.
test("the scanner's replies to its output switch and to the error beep are not scans", async () => {
    answerWith();
    const scanner = await openRepliesScanner();
    await scanAndSettle(scanner, "PART");
    await scanAndSettle(scanner, "ELSEWHERE");
    await animationFrame();
    expect(scanner.replyCount).toBe(2);
    expect.verifySteps(["screen PART", "screen ELSEWHERE", "ELSEWHERE"]);
    expect(scanner.sent).toEqual([HONEYWELL_ERROR_BEEP]);
    await openLastScans();
    expect(recentCodes()).toEqual(["ELSEWHERE", "PART"]);
});

test("a Honeywell refusal sends one razz and its reply leaves an incoming scan intact", async () => {
    const scanner = new FakeScanner({ canBeep: true, canRazz: true, replies: true });
    const { focus } = await openOdoo({ scanner });
    await mountWithCleanup(ScanBox);
    await scanAndSettle(scanner, "PART");
    expect.verifySteps(["screen PART"]);
    expect(scanner.sent).toHaveLength(1);

    focus.inOdoo = false;
    scanner.scan("IGNORED");
    focus.inOdoo = true;
    scanner.send(honeywellReport("PA", { continued: true }));
    await Promise.resolve();
    expect(scanner.replyCount).toBe(3);
    expect(scanner.sent.slice(1)).toEqual([
        [
            0xfd,
            [
                0x0d, 0x16, 0x4d, 0x0d, 0x3a, 0x2a, 0x3a, 0x42, 0x45, 0x50, 0x45, 0x4d, 0x4e,
                0x2e, ...Array(49).fill(0),
            ],
        ],
    ]);
    await scanAndSettle(scanner, "RT");
    expect.verifySteps(["screen PART"]);
    expect(scanner.sent).toHaveLength(2);
    await openLastScans();
    expect(recentCodes()).toEqual(["PART", "PART"]);
    expect(recentOutcomes()).toHaveLength(3);
});

test("a device reply doesn't complete a test scan", async () => {
    answerWith(SHELF);
    const scanner = await openRepliesScanner();
    await startTest();
    scanner.send(honeywellReply("BEPEXE4"));
    await animationFrame();
    expect(TEST_RESULT).toHaveText("Scan any barcode now.");
    await scanAndSettle(scanner, "PART");
    await animationFrame();
    expect(TEST_RESULT).toHaveText(/PART arrived straight to Odoo/);
    await contains(`${LAST_SCANS} summary`).click();
    expect(recentCodes()).toEqual(["PART"]);
    expect.verifySteps([]);
});

test("a reply to a scanned setup code and a status report are not scans", async () => {
    answerWith(SHELF);
    const { scanner } = await openOdoo();
    await mountWithCleanup(ScanBox);
    scanner.send(honeywellReply("PAPHHC"));
    scanner.send(honeywellReport("STATUS"), performance.now(), 3);
    await animationFrame();
    await animationFrame();
    expect(".o_notification").toHaveCount(0);
    await contains(BUTTON).click();
    expect(recentCodes()).toEqual([]);
    await scanAndSettle(scanner, "PART");
    expect.verifySteps(["screen PART"]);
});

const SWITCH_OFFER = ".o_notification:contains(Switch the scanner?)";

async function typeCode(text, gapMs = 10) {
    let keyTime = performance.now();
    const unpatch = patch(KeyboardEvent.prototype, {
        get timeStamp() {
            return keyTime;
        },
    });
    try {
        for (const key of [...text, "Enter"]) {
            await press(key);
            keyTime += gapMs;
        }
    } finally {
        unpatch();
    }
    await animationFrame();
}

test.tags("desktop");
test("a code typed at scanner speed offers the switch once, and shows the codes", async () => {
    onRpc("direct.scanner", "setup_guides", () => [GUIDE]);
    await openOdoo({ allowed: [] });
    const note = document.createElement("input");
    document.body.append(note);
    note.focus();
    await typeCode("1g07c02");
    expect(note).toHaveValue("1g07c02");
    expect(SWITCH_OFFER).toHaveCount(1);
    await typeCode("1g07c03");
    expect(SWITCH_OFFER).toHaveCount(1);
    await contains(".o_notification_buttons button:contains(Show the codes)").click();
    expect(queryAllTexts(".o_dialog figcaption")).toEqual([
        "1. HID POS mode",
        "2. Presentation Mode",
    ]);
    note.remove();
});

test.tags("desktop");
test("the offer comes once a page, even after Not now", async () => {
    await openOdoo({ allowed: [] });
    await typeCode("1g07c02");
    await contains(".o_notification_buttons button:contains(Not now)").click();
    await typeCode("1g07c03");
    expect(SWITCH_OFFER).toHaveCount(0);
});

test.tags("desktop");
test("slow typing never offers the switch", async () => {
    await openOdoo({ allowed: [] });
    await typeCode("1g07c02", 60);
    expect(SWITCH_OFFER).toHaveCount(0);
});

test("a computer told not to ask is never offered the switch", async () => {
    localStorage.setItem(NO_SWITCH_OFFER_KEY, "1");
    await openOdoo({ allowed: [] });
    await typeCode("1g07c02");
    expect(SWITCH_OFFER).toHaveCount(0);
});

test.tags("desktop");
test("Don't ask on this computer is remembered", async () => {
    await openOdoo({ allowed: [] });
    await typeCode("1g07c02");
    await contains(`.o_notification_buttons button:contains("Don't ask")`).click();
    expect(localStorage.getItem(NO_SWITCH_OFFER_KEY)).toBe("1");
    expect(SWITCH_OFFER).toHaveCount(0);
});

class BackorderDialog extends Component {
    static components = { Dialog };
    static template = xml`
        <Dialog title="'Create Backorder?'">
            You have processed less than the initial demand.
            <input class="o_backorder_note" aria-label="Note"/>
            <t t-set-slot="footer">
                <button class="btn btn-primary" t-on-click="() => this.answer('Create Backorder')">Create Backorder</button>
                <button class="btn btn-secondary" t-on-click="() => this.answer('No Backorder')">No Backorder</button>
            </t>
        </Dialog>`;

    answer(choice) {
        expect.step(choice);
        this.env.dialogData.close();
    }
}

function tapTarget(element) {
    const { x, y, width, height } = element.getBoundingClientRect();
    return document.elementFromPoint(x + width / 2, y + height / 2);
}

// Runs in the phone and desktop suites. Found on a phone: the offer stayed
// over the backorder dialog and took the tap meant for its buttons.
test("an open dialog keeps its buttons, and the offer comes back once it is answered", async () => {
    await openOdoo({ allowed: [] });
    await typeCode("1g07c02");
    expect(SWITCH_OFFER).toHaveCount(1);
    getService("dialog").add(BackorderDialog);
    // The dialog takes the screen once it is mounted; the page settles a frame later.
    await animationFrame();
    await animationFrame();
    expect(SWITCH_OFFER).toHaveCount(0);
    const buttons = queryAll(".o_dialog .modal-footer button");
    expect(buttons).toHaveLength(2);
    for (const button of buttons) {
        expect(tapTarget(button)).toBe(button, {
            message: `${button.textContent} takes its own tap`,
        });
    }
    await contains(".o_dialog .modal-footer button:contains(No Backorder)").click();
    await animationFrame();
    expect.verifySteps(["No Backorder"]);
    expect(SWITCH_OFFER).toHaveCount(1);
});

test.tags("desktop");
test("a code typed while a dialog is open is offered once the dialog closes", async () => {
    await openOdoo({ allowed: [] });
    getService("dialog").add(BackorderDialog);
    await animationFrame();
    await typeCode("1g07c02");
    expect(".o_backorder_note").toHaveValue("1g07c02");
    expect(SWITCH_OFFER).toHaveCount(0);
    await contains(".o_dialog .modal-footer button:contains(Create Backorder)").click();
    await animationFrame();
    expect.verifySteps(["Create Backorder"]);
    expect(SWITCH_OFFER).toHaveCount(1);
});

test.tags("desktop");
test("a waiting offer stays away once another tab says not to ask", async () => {
    await openOdoo({ allowed: [] });
    await typeCode("1g07c02");
    getService("dialog").add(BackorderDialog);
    await animationFrame();
    localStorage.setItem(NO_SWITCH_OFFER_KEY, "1");
    await contains(".o_dialog .modal-footer button:contains(No Backorder)").click();
    await animationFrame();
    expect.verifySteps(["No Backorder"]);
    expect(SWITCH_OFFER).toHaveCount(0);
});

test.tags("desktop");
test("with one scanner connected, the codes offer a second one its own model and Connect", async () => {
    const scanner = new FakeScanner();
    onRpc("direct.scanner", "setup_guides", () => [
        guide(1, "Connected", { usb_vendor_id: scanner.vendorId }),
        guide(2, "Typing"),
    ]);
    useFakeHid({ allowed: [scanner] });
    await mountWithCleanup(WebClient);
    await animationFrame();
    localStorage.setItem("direct_scanner.model_id", "2");
    await typeCode("1g07c02");
    await contains(".o_notification_buttons button:contains(Show the codes)").click();
    expect(queryAllTexts(".o_dialog figcaption")).toEqual(["1. Typing mode"]);
    expect(".o_dialog button:contains(Connect scanner)").toHaveCount(1);
});

async function sendFirmware(scanner, name, serial, version, betweenReports = () => {}) {
    const application = version ? `Software Part Number: ${version}\r\n` : "";
    const reply =
        `REVINFProduct Name: ${name}\r\nBoot Revision: BOOT\r\n` +
        application + `Serial Number: ${serial}\r\nSupported IF: Standard\r\n\x06.`;
    for (let offset = 0; offset < reply.length; offset += 56) {
        scanner.send(honeywellReport(reply.slice(offset, offset + 56), {
            continued: offset + 56 < reply.length,
            symbology: "]Z6",
            codeId: 0x36,
        }));
        if (offset === 0) {
            await betweenReports();
        }
    }
}

function firmwareCommands(scanner) {
    return scanner.sent
        .map(([, bytes]) => new TextDecoder().decode(Uint8Array.from(bytes.slice(4, bytes[0] + 1))))
        .filter((command) => command.endsWith("REVINF."));
}

const FIRMWARE_WARNING = `${BUTTON}.o_direct_scanner_firmware_warning`;

test("an unlisted base can report firmware while a split barcode arrives", async () => {
    const scanner = Object.assign(new FakeScanner({ canRazz: true }), { productId: 0xfedc, productName: "CCB" });
    answerWith();
    onRpc("direct.scanner", "record_firmware", ({ args: [, , reading] }) => {
        expect.step([reading.kind, reading.serial, reading.version]);
        return reading.kind === "base"
            ? { status: "outdated", minimum: "GK000600BAA" }
            : { status: "unknown" };
    });
    await openOdoo({ scanner });
    await sendFirmware(scanner, "Voyager XP 1472g Wireless Scanner", "OTHER-TAB", "FK000221BAA");
    expect.verifySteps([]);
    expect(firmwareCommands(scanner)).toEqual(["REVINF."]);
    scanner.send(honeywellReport("FAST", { continued: true }));
    await sendFirmware(
        scanner, "14XX Charge & Communication Base", "BASE-001", "GK000470BAA", async () => {
            scanner.scan("SCAN");
            await animationFrame();
            expect.verifySteps(["FASTSCAN"]);
        }
    );
    await animationFrame();
    expect(FIRMWARE_WARNING).toHaveCount(1);
    await contains(BUTTON).click();
    expect(PANEL).toHaveText(/GK000470BAA, needs GK000600BAA or newer · Update with EZConfig/);
    expect(PANEL).toHaveText(/Scanner not checked yet/);
    expect(firmwareCommands(scanner)).toEqual(["REVINF.", ":*:REVINF."]);
    await advanceTime(1600);
    await contains(TEST_BUTTON).click();
    await scanAndSettle(scanner, "WAKE");
    expect(TEST_RESULT).toHaveText(/WAKE arrived straight to Odoo/);
    await sendFirmware(scanner, "Voyager XP 1472g Wireless Area-Imaging Scanner", "SCAN-001", "unrecognized");
    await animationFrame();
    expect(PANEL).toHaveText(/SCAN-001.*unrecognized/);
    expect(FIRMWARE_WARNING).toHaveCount(1);
    expect.verifySteps([
        ["base", "BASE-001", "GK000470BAA"],
        ["scanner", "SCAN-001", "unrecognized"],
    ]);
});

test("a disconnect discards a partial response and a current base has no warning", async () => {
    const scanner = Object.assign(new FakeScanner({ canRazz: true }), { productId: 0x1193 });
    onRpc("direct.scanner", "record_firmware", ({ args: [, , reading] }) => {
        expect.step(reading.serial);
        return { status: "current" };
    });
    const { hid } = await openOdoo({ scanner });
    scanner.send(honeywellReport("REVINFProduct Name: 14XX Base\r\n", {
        continued: true,
        symbology: "]Z0",
    }));
    hid.notify("disconnect", scanner);
    scanner.send(honeywellReport("Serial Number: DROPPED\r\n\x06.", { symbology: "]Z0" }));
    hid.notify("connect", scanner);
    await animationFrame();
    await sendFirmware(scanner, "14XX Base", "CURRENT", "GK999999BAA");
    await animationFrame();
    expect(FIRMWARE_WARNING).toHaveCount(0);
    expect.verifySteps(["CURRENT"]);
});

test("a non-Honeywell scanner receives no firmware queries", async () => {
    const scanner = Object.assign(new FakeScanner({ canRazz: true }), {
        vendorId: 0x1234,
        productId: 0x1193,
    });
    await openOdoo({ scanner });
    expect(scanner.sent).toEqual([]);
});

test("a corded Voyager is recognized from its reply and is never queried through a base", async () => {
    const scanner = Object.assign(new FakeScanner({ canRazz: true }), {
        productId: 0xfedd,
        productName: "HID barcode scanner",
    });
    onRpc("direct.scanner", "record_firmware", ({ args: [productId, , reading] }) => {
        expect.step([productId, reading.kind, reading.serial, reading.product]);
        return { status: "no_minimum" };
    });
    await openOdoo({ scanner });
    await sendFirmware(scanner, "Voyager XP 1470g", "CORDED", "FX000221BAA");
    await animationFrame();
    await contains(BUTTON).click();
    expect(PANEL).toHaveText(/Scanner CORDED.*FX000221BAA/);
    expect(PANEL).not.toHaveText(/Base/);
    expect(firmwareCommands(scanner)).toEqual(["REVINF."]);
    expect.verifySteps([[0xfedd, "scanner", "CORDED", "Voyager XP 1470g"]]);
});

test("a Honeywell device that gives no firmware reply still accepts Test scan", async () => {
    const scanner = Object.assign(new FakeScanner({ canRazz: true }), {
        productId: 0xfede,
        productName: "HID barcode scanner",
    });
    onRpc("direct.scanner", "record_firmware", () => expect.step("unexpected firmware"));
    await openOdoo({ scanner });
    await contains(BUTTON).click();
    expect(PANEL).toHaveText(/Firmware not checked yet/);
    expect(scanner.sent).toHaveLength(1);
    await contains(TEST_BUTTON).click();
    await scanAndSettle(scanner, "NO-FIRMWARE");
    expect(TEST_RESULT).toHaveText(/NO-FIRMWARE arrived straight to Odoo/);
    await advanceTime(1600);
    await contains(TEST_BUTTON).click();
    await scanAndSettle(scanner, "AFTER-TIMEOUT");
    expect(TEST_RESULT).toHaveText(/AFTER-TIMEOUT arrived straight to Odoo/);
    expect(firmwareCommands(scanner)).toEqual(["REVINF.", "REVINF."]);
    expect(PANEL).toHaveText(/Firmware not checked yet/);
    expect.verifySteps([]);
});
