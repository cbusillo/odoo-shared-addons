export const BARCODE_SCANNER_PAGE = 0x8c;

// Symbology Identifiers 1-3 carry the AIM identifier: "]", code character, modifier.
const SYMBOLOGY_IDENTIFIER = [0xfb, 0xfc, 0xfd].map(scannerUsage);
const DECODED_DATA = scannerUsage(0xfe);
const DATA_CONTINUED = scannerUsage(0xff);
// https://www.usb.org/sites/default/files/pos1_03.pdf#page=21
const ERROR_BEEP = scannerUsage(0x85);
const HONEYWELL_COMMAND_REPORT = 0xfd;
const HONEYWELL_RAZZ = "BEPEMN";
const HONEYWELL_RAZZ_PAYLOAD = new TextEncoder().encode("\x16M\r:*:" + HONEYWELL_RAZZ + ".");
const LONGEST_PAUSE_IN_MS = 1000;
const AIM_FLAG = 0x5d;
// ISO/IEC 15424:2025 4.4.38: code character Z is data that came from no
// barcode. Honeywell's reply to a command arrives on the scan report as "]Z6".
// https://github.com/HenkVanAsselt/python_hon_usbhid#menu-commands--configuration-commands
const NOT_FROM_A_BARCODE = 0x5a;

export const REFUSED = {
    background: "background",
    busy: "busy",
    cutOff: "cut_off",
    unreadable: "unreadable",
};

/**
 * @typedef {{ reportId: number, size: number, hasLength: boolean, symbologyAt: number[], textStart: number, textSize: number, continuedBit: number | null }} ScanLayout
 * @typedef {{ reportId: number, size: number, bit: number }} Beep
 */

function scannerUsage(id) {
    return BARCODE_SCANNER_PAGE * 0x10000 + id;
}

function usageIndex(item, usage) {
    if (item.isRange) {
        const isInside = usage >= item.usageMinimum && usage <= item.usageMaximum;
        return isInside ? usage - item.usageMinimum : -1;
    }
    return (item.usages || []).indexOf(usage);
}

function findField(report, usage) {
    let bit = 0;
    for (const item of report.items) {
        const index = usageIndex(item, usage);
        if (index >= 0) {
            return { item, bit: bit + index * item.reportSize, count: item.reportCount - index };
        }
        bit += item.reportSize * item.reportCount;
    }
    return null;
}

/** @returns {ScanLayout | null} */
function readLayout(report) {
    const text = findField(report, DECODED_DATA);
    const symbology = SYMBOLOGY_IDENTIFIER.map((usage) => findField(report, usage));
    if (![text, ...symbology].every(isByteField)) {
        return null;
    }
    return {
        reportId: report.reportId,
        size: reportSize(report),
        hasLength: Math.min(symbology[0].bit, text.bit) > 0,
        symbologyAt: symbology.map(({ bit }) => bit / 8),
        textStart: text.bit / 8,
        textSize: text.count,
        continuedBit: findField(report, DATA_CONTINUED)?.bit ?? null,
    };
}

function isByteField(field) {
    return Boolean(field) && field.item.reportSize === 8 && field.count > 0 && !(field.bit % 8);
}

function reportSize(report) {
    const bits = report.items.reduce((sum, item) => sum + item.reportSize * item.reportCount, 0);
    return Math.ceil(bits / 8);
}

function isSettableBit(field) {
    const { item, count } = field;
    return item.reportSize === 1 && count > 0 && !item.isArray && !item.isConstant;
}

function findBeep(collections, usage) {
    for (const collection of collections) {
        for (const report of collection.outputReports || []) {
            const field = findField(report, usage);
            if (field && isSettableBit(field)) {
                return { reportId: report.reportId, size: reportSize(report), bit: field.bit };
            }
        }
        const nested = findBeep(collection.children || [], usage);
        if (nested) {
            return nested;
        }
    }
    return null;
}

/** @returns {Beep | null} */
export function findErrorBeep(collections) {
    return findBeep(collections, ERROR_BEEP);
}

/**
 * @param {Beep} beep
 * @returns {Uint8Array}
 */
export function beepReport({ size, bit }) {
    const data = new Uint8Array(size);
    data[Math.floor(bit / 8)] = 1 << (bit % 8);
    return data;
}

// https://sps-support.honeywell.com/s/article/How-to-send-a-beep-from-the-host-to-the-scanner
export function findHoneywellRazz(collections) {
    for (const collection of collections) {
        for (const report of collection.outputReports || []) {
            if (report.reportId === HONEYWELL_COMMAND_REPORT) {
                const size = reportSize(report);
                if (size > HONEYWELL_RAZZ_PAYLOAD.length) {
                    const data = new Uint8Array(size);
                    data[0] = HONEYWELL_RAZZ_PAYLOAD.length;
                    data.set(HONEYWELL_RAZZ_PAYLOAD, 1);
                    return { reportId: report.reportId, data };
                }
            }
        }
        const nested = findHoneywellRazz(collection.children || []);
        if (nested) {
            return nested;
        }
    }
    return null;
}

/** @returns {ScanLayout | null} */
export function findScanLayout(collections) {
    for (const collection of collections) {
        for (const report of collection.inputReports || []) {
            const layout = readLayout(report);
            if (layout) {
                return layout;
            }
        }
        const nested = findScanLayout(collection.children || []);
        if (nested) {
            return nested;
        }
    }
    return null;
}

function isLetter(byte) {
    return (byte >= 0x41 && byte <= 0x5a) || (byte >= 0x61 && byte <= 0x7a);
}

// A decoded barcode names its symbology. Anything else on the same report,
// such as a reply to a beep or to a scanned setup code, is not a scan.
function isDecodedBarcode(layout, data) {
    const [flag, symbology] = layout.symbologyAt.map((at) => data.getUint8(at));
    return flag === AIM_FLAG && isLetter(symbology) && symbology !== NOT_FROM_A_BARCODE;
}

function readText(layout, data) {
    const field = new Uint8Array(data.buffer, data.byteOffset + layout.textStart, layout.textSize);
    const length = layout.hasLength ? data.getUint8(0) : lengthBeforePadding(field);
    const text = field.slice(0, length);
    return length > 0 && length <= field.length && !text.includes(0) ? text : null;
}

// A command reply can arrive between two parts of a barcode.
export function isHoneywellRazzReply(layout, data) {
    const [flagAt, symbologyAt] = layout.symbologyAt;
    if (
        data.byteLength < Math.max(layout.textStart + layout.textSize, symbologyAt + 1) ||
        data.getUint8(flagAt) !== AIM_FLAG ||
        data.getUint8(symbologyAt) !== NOT_FROM_A_BARCODE
    ) {
        return false;
    }
    const text = readText(layout, data);
    const reply = new TextDecoder().decode(text || undefined);
    return reply.startsWith(HONEYWELL_RAZZ) || reply.startsWith(":*:" + HONEYWELL_RAZZ);
}

function lengthBeforePadding(field) {
    const firstEmpty = field.indexOf(0);
    if (firstEmpty < 0) {
        return field.length;
    }
    return field.subarray(firstEmpty).some(Boolean) ? 0 : firstEmpty;
}

function isContinued(layout, data) {
    if (layout.continuedBit === null) {
        return false;
    }
    const byte = data.getUint8(Math.floor(layout.continuedBit / 8));
    return Boolean(byte & (1 << (layout.continuedBit % 8)));
}

export class ScanAssembler {
    constructor(layout) {
        this.layout = layout;
        this.restart();
    }

    restart() {
        this.parts = [];
        this.refused = null;
        this.hasReportedRefusal = false;
        this.lastPartAt = null;
    }

    interrupt(reason) {
        if (this.lastPartAt !== null) {
            this.refused ||= reason;
        }
    }

    /**
     * @param {DataView} data
     * @param {string | null} refusal
     * @param {number} now
     * @returns {{ code?: string, refused?: string } | null}
     */
    add(data, refusal, now) {
        const namesSymbology = data.byteLength > Math.max(...this.layout.symbologyAt);
        if (namesSymbology && !isDecodedBarcode(this.layout, data)) {
            this.interrupt(REFUSED.cutOff);
            return null;
        }
        if (this.lastPartAt !== null && now - this.lastPartAt > LONGEST_PAUSE_IN_MS) {
            // A late part may be the tail of the last scan or a new scan; say so.
            this.refused = REFUSED.cutOff;
            this.hasReportedRefusal = false;
        }
        this.lastPartAt = now;
        if (data.byteLength < this.layout.size) {
            this.refused = REFUSED.unreadable;
            this.hasReportedRefusal = true;
            return { refused: this.refused };
        }
        const text = readText(this.layout, data);
        this.refused ||= refusal || (text ? null : REFUSED.unreadable);
        this.parts.push(...(text || []));
        if (isContinued(this.layout, data)) {
            return null;
        }
        const { parts, refused, hasReportedRefusal } = this;
        this.restart();
        if (hasReportedRefusal) {
            return null;
        }
        return refused ? { refused } : readCode(parts);
    }
}

function readCode(bytes) {
    try {
        const text = new TextDecoder("utf-8", { fatal: true }).decode(new Uint8Array(bytes));
        const code = text.trim();
        return code ? { code } : { refused: REFUSED.unreadable };
    } catch {
        return { refused: REFUSED.unreadable };
    }
}
