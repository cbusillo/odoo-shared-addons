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

// https://www.usb.org/sites/default/files/pos1_03.pdf#page=37
export const USB_STANDARD_REPORT = {
    reportId: 2,
    items: [SYMBOLOGY, field([0xfe], 8, 50), CONTINUED],
};

export function honeywellReport(text, { continued = false, length = text.length } = {}) {
    const bytes = new Uint8Array(63);
    bytes.set([length, ...new TextEncoder().encode("]Q3")]);
    bytes.set(new TextEncoder().encode(text), 4);
    bytes[60] = 0x73;
    bytes[62] = continued ? 1 : 0;
    return new DataView(bytes.buffer);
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

    async open() {
        this.opened = true;
    }

    async sendFeatureReport() {
        throw new DOMException("No such report", "NotAllowedError");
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

export function useFakeHid({ allowed = [], choices = [], enabled = true, hasWebHid = true } = {}) {
    const hid = Object.assign(new FakeHid(), { allowed, choices });
    const focus = { inOdoo: true };
    patchWithCleanup(navigator, { hid: hasWebHid ? hid : undefined });
    patchWithCleanup(document, { hasFocus: () => focus.inOdoo });
    patchWithCleanup(session, { direct_scanner_enabled: enabled });
    return { hid, focus };
}
