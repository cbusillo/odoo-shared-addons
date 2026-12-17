import { patchWithCleanup } from "@web/../tests/web_test_helpers";
import { session } from "@web/session";

const PAGE = 0x8c0000;

function field(usages, reportSize, reportCount) {
    return { usages: usages.map((id) => PAGE + id), isRange: false, reportSize, reportCount };
}

const SYMBOLOGY = field([0xfb, 0xfc, 0xfd], 8, 3);
const CONTINUED = field([0xff], 1, 8);

export const HONEYWELL_REPORT = {
    reportId: 2,
    items: [field([], 8, 1), SYMBOLOGY, field([0xfe], 8, 56), field([], 8, 2), CONTINUED],
};

// https://prod-edam.honeywell.com/content/dam/honeywell-edam/sps/siot/ja/products/barcode-scan-engines-modules-and-decoding-software/2d-barcode-scan-engines/common/documents/sps-siot-optical-sensing-usb-interfaces-app-note-usb-ciid-178783.pdf#page=16
export const HONEYWELL_TRIGGER_REPORT = {
    reportId: 4,
    items: [field([], 1, 5), field([0x85, 0x86], 1, 2), field([], 1, 1)],
};

// https://www.usb.org/sites/default/files/pos1_03.pdf#page=37
export const USB_STANDARD_REPORT = {
    reportId: 2,
    items: [SYMBOLOGY, field([0xfe], 8, 50), CONTINUED],
};

export function honeywellReport(
    text,
    { continued = false, length = text.length, symbology = "]Q3", codeId = 0x73 } = {}
) {
    const bytes = new Uint8Array(63);
    bytes.set([length, ...new TextEncoder().encode(symbology)]);
    bytes.set(new TextEncoder().encode(text), 4);
    bytes[60] = codeId;
    bytes[62] = continued ? 1 : 0;
    return new DataView(bytes.buffer);
}

// A Honeywell echoes a command it ran, then ACK and a period, as data from no barcode.
// https://github.com/HenkVanAsselt/python_hon_usbhid#menu-commands--configuration-commands
export function honeywellReply(command) {
    return honeywellReport(`${command}\x06.`, { symbology: "]Z6", codeId: 0x36 });
}

export function usbStandardReport(text) {
    const bytes = new Uint8Array(54);
    bytes.set(new TextEncoder().encode(`]Q3${text}`));
    return new DataView(bytes.buffer);
}

export class FakeScanner extends EventTarget {
    vendorId = 0x0c2e;
    productId = 0x1234;
    productName = "Voyager 1472g";
    opened = false;
    collections = [{ usagePage: 0x8c, usage: 2, inputReports: [HONEYWELL_REPORT], children: [] }];
    sent = [];
    replyCount = 0;

    // A scanner that replies answers every report Odoo sends it, like the
    // Honeywell base that looped on its own beep replies. The cap keeps a
    // looping build from hanging the test.
    constructor({ canBeep = false, replies = false } = {}) {
        super();
        this.replies = replies;
        if (canBeep) {
            this.collections[0].outputReports = [HONEYWELL_TRIGGER_REPORT];
        }
    }

    async sendReport(reportId, data) {
        this.sent.push([reportId, [...data]]);
        this.reply(`${reportId}:${[...data]}`);
    }

    async open() {
        this.opened = true;
    }

    async sendFeatureReport(reportId, data) {
        if (!this.replies) {
            throw new DOMException("No such report", "NotAllowedError");
        }
        this.reply(`${reportId}:${[...data]}`);
    }

    reply(command) {
        if (this.replies && this.replyCount++ < 5) {
            Promise.resolve().then(() => this.send(honeywellReply(command)));
        }
    }

    send(data, now = performance.now(), reportId = 2) {
        const report = new Event("inputreport");
        for (const [name, value] of Object.entries({
            device: this,
            reportId,
            data,
            timeStamp: now,
        })) {
            Object.defineProperty(report, name, { value });
        }
        this.dispatchEvent(report);
    }

    scan(text) {
        this.send(honeywellReport(text));
    }
}

class FakeHid extends EventTarget {
    allowed = [];
    choices = [];

    async getDevices() {
        return this.allowed;
    }

    async requestDevice() {
        return this.choices;
    }

    notify(type, device) {
        const event = new Event(type);
        event.device = device;
        this.dispatchEvent(event);
    }
}

/** Web Locks shared by every "tab" in one test: granted in turn, `ifAvailable` and `steal` as browsers do. */
export class FakeLocks {
    held = new Map();

    async request(name, options, callback) {
        if (typeof options === "function") {
            [callback, options] = [options, {}];
        }
        const current = this.held.get(name);
        if (current && options.steal) {
            this.held.delete(name);
            current.steal();
        } else if (current) {
            if (options.ifAvailable) {
                return callback(null);
            }
            await current.released;
            return this.request(name, options, callback);
        }
        const { promise: stolen, reject: steal } = Promise.withResolvers();
        const { promise: released, resolve: release } = Promise.withResolvers();
        const entry = { released, steal: () => steal(new DOMException("Lock stolen", "AbortError")) };
        this.held.set(name, entry);
        try {
            return await Promise.race([callback({ name, mode: "exclusive" }), stolen]);
        } finally {
            if (this.held.get(name) === entry) {
                this.held.delete(name);
            }
            release();
        }
    }

    async query() {
        return { held: [...this.held.keys()].map((name) => ({ name })), pending: [] };
    }
}

let databaseCount = 0;

export function useFakeHid({
    allowed = [],
    choices = [],
    enabled = true,
    hasWebHid = true,
    keepsScans = false,
    db = `scanner_test_${++databaseCount}_${Date.now()}`,
} = {}) {
    const hid = Object.assign(new FakeHid(), { allowed, choices });
    const focus = { inOdoo: true };
    patchWithCleanup(navigator, { hid: hasWebHid ? hid : undefined });
    // A test may open Odoo again in the same "browser", keeping the locks other tabs hold.
    if (!navigator.locks.fake) {
        const fake = new FakeLocks();
        patchWithCleanup(navigator.locks, {
            fake,
            request: (...args) => fake.request(...args),
            query: () => fake.query(),
        });
    }
    patchWithCleanup(document, { hasFocus: () => focus.inOdoo });
    // Each test keeps its scans under its own database name, so none sees another's.
    patchWithCleanup(session, {
        direct_scanner_enabled: enabled,
        direct_scanner_keeps_scans: keepsScans,
        db,
    });
    return { hid, focus, db };
}
