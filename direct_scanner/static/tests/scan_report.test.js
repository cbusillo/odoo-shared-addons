import { expect, test } from "@odoo/hoot";
import {
    REFUSED,
    ScanAssembler,
    beepReport,
    findBeepLayout,
    findScanLayout,
} from "@direct_scanner/scan_report";
import {
    HONEYWELL_REPORT,
    HONEYWELL_TRIGGER_REPORT,
    USB_STANDARD_REPORT,
    honeywellReply,
    honeywellReport,
    usbStandardReport,
} from "./fake_scanner";

function assemblerFor(report) {
    return new ScanAssembler(findScanLayout([{ inputReports: [report], children: [] }]));
}

test("a code reads the same from Honeywell's layout and the USB standard's layout", () => {
    const code = "9141941951/R5321";
    expect(assemblerFor(HONEYWELL_REPORT).add(honeywellReport(code), null, 0)).toEqual({ code });
    expect(assemblerFor(USB_STANDARD_REPORT).add(usbStandardReport(code), null, 0)).toEqual({
        code,
    });
});

test("a scanner's added line ending is not part of the code", () => {
    const scan = assemblerFor(HONEYWELL_REPORT).add(honeywellReport(" 1G07C02\r\n"), null, 0);
    expect(scan).toEqual({ code: "1G07C02" });
});

test("a long code arrives once, whole", () => {
    const assembler = assemblerFor(HONEYWELL_REPORT);
    expect(assembler.add(honeywellReport("A".repeat(56), { continued: true }), null, 0)).toBe(null);
    expect(assembler.add(honeywellReport("B"), null, 5)).toEqual({ code: `${"A".repeat(56)}B` });
});

test("a pause, a lost focus or an unreadable part drops the whole scan and not the next one", () => {
    const first = honeywellReport("FIRST", { continued: true });
    const tail = honeywellReport("TAIL");
    const unreadable = honeywellReport("FIRST", { continued: true, length: 60 });
    const cases = [
        { part: first, refusal: null, tailAt: 5000, refused: REFUSED.cutOff },
        { part: first, refusal: REFUSED.background, tailAt: 5, refused: REFUSED.background },
        { part: unreadable, refusal: null, tailAt: 5, refused: REFUSED.unreadable },
    ];
    for (const { part, refusal, tailAt, refused } of cases) {
        const assembler = assemblerFor(HONEYWELL_REPORT);
        expect(assembler.add(part, refusal, 0)).toBe(null);
        expect(assembler.add(tail, null, tailAt)).toEqual({ refused });
        expect(assembler.add(honeywellReport("NEXT"), null, tailAt + 1)).toEqual({ code: "NEXT" });
    }
});

test("text that does not match the declared layout is refused, not guessed", () => {
    const assembler = assemblerFor(USB_STANDARD_REPORT);
    expect(assembler.add(usbStandardReport("OLD\0TEXT"), null, 0)).toEqual({
        refused: REFUSED.unreadable,
    });
    const notText = usbStandardReport("AB");
    notText.setUint8(4, 0xff);
    expect(assembler.add(notText, null, 1)).toEqual({ refused: REFUSED.unreadable });
});

test("a report shorter than its layout never lets the rest of the scan through", () => {
    const assembler = assemblerFor(HONEYWELL_REPORT);
    const refused = REFUSED.unreadable;
    const whole = honeywellReport("A".repeat(56), { continued: true });
    expect(assembler.add(new DataView(whole.buffer, 0, 62), null, 0)).toEqual({ refused });
    expect(assembler.add(honeywellReport("TAIL"), null, 1)).toBe(null);
    expect(assembler.add(honeywellReport("NEXT"), null, 2)).toEqual({ code: "NEXT" });
});

test("a scan more than a second after a short report is read, not taken for its tail", () => {
    const assembler = assemblerFor(HONEYWELL_REPORT);
    const whole = honeywellReport("A".repeat(56), { continued: true });
    expect(assembler.add(new DataView(whole.buffer, 0, 62), null, 0)).toEqual({
        refused: REFUSED.unreadable,
    });
    expect(assembler.add(honeywellReport("NEXT"), null, 1500)).toEqual({ code: "NEXT" });
});

test("only a report whose symbology names a barcode is a scan", () => {
    const assembler = assemblerFor(HONEYWELL_REPORT);
    const notScans = [
        honeywellReply("BEPEXE4"),
        honeywellReport("NO SYMBOLOGY", { symbology: "\0\0\0" }),
        honeywellReport("NOT AIM", { symbology: "Q3]" }),
    ];
    for (const report of notScans) {
        expect(assembler.add(report, null, 0)).toBe(null);
    }
    const otherBarcode = honeywellReport("KOREA POST", { symbology: "]X0", codeId: 0x3f });
    expect(assembler.add(otherBarcode, null, 1)).toEqual({ code: "KOREA POST" });
    const qrLikeAReply = honeywellReport("BEPEXE4\x06.", { symbology: "]Q1" });
    expect(assembler.add(qrLikeAReply, null, 2)).toEqual({ code: "BEPEXE4\x06." });
});

test("a reply between the parts of a long code leaves the code whole", () => {
    const assembler = assemblerFor(HONEYWELL_REPORT);
    expect(assembler.add(honeywellReport("A".repeat(56), { continued: true }), null, 0)).toBe(null);
    expect(assembler.add(honeywellReply("BEPEXE4"), null, 1)).toBe(null);
    expect(assembler.add(honeywellReport("B"), null, 2)).toEqual({ code: `${"A".repeat(56)}B` });
});

test("a device that can't name a scan's symbology has no layout", () => {
    const textOnly = { reportId: 1, items: [{ ...USB_STANDARD_REPORT.items[1] }] };
    for (const report of [{ reportId: 1, items: [] }, textOnly]) {
        expect(findScanLayout([{ inputReports: [report], children: [] }])).toBe(null);
    }
});

const SCANNER_PAGE = 0x8c0000;
const GOOD_BEEP = SCANNER_PAGE + 0x86;
const ERROR_BEEP = SCANNER_PAGE + 0x85;

function bits(usages, reportCount = usages.length, extra = {}) {
    return { usages, isRange: false, reportSize: 1, reportCount, ...extra };
}

function sentFor(collections, kind) {
    const beep = findBeepLayout(collections)[kind];
    return beep && [beep.reportId, [...beepReport(beep)]];
}

test("Honeywell's trigger report beeps good on bit 6 and error on bit 5", () => {
    const collections = [{ outputReports: [HONEYWELL_TRIGGER_REPORT], children: [] }];
    expect(sentFor(collections, "good")).toEqual([4, [0x40]]);
    expect(sentFor(collections, "error")).toEqual([4, [0x20]]);
});

test("each beep is found in its own report, past padding into the next byte", () => {
    const collections = [
        {
            outputReports: [{ reportId: 5, items: [bits([], 3), bits([ERROR_BEEP]), bits([], 4)] }],
            children: [
                {
                    outputReports: [
                        { reportId: 6, items: [bits([], 8), bits([GOOD_BEEP]), bits([], 7)] },
                    ],
                    children: [],
                },
            ],
        },
    ];
    expect(sentFor(collections, "error")).toEqual([5, [0x08]]);
    expect(sentFor(collections, "good")).toEqual([6, [0x00, 0x01]]);
});

test("a beep usage in an array, a constant or past its field's count is never sent", () => {
    for (const item of [
        bits([GOOD_BEEP, ERROR_BEEP], 1, { isArray: true }),
        bits([GOOD_BEEP, ERROR_BEEP], 2, { isConstant: true }),
        bits([ERROR_BEEP, GOOD_BEEP], 1),
    ]) {
        const collections = [{ outputReports: [{ reportId: 4, items: [item] }], children: [] }];
        expect(sentFor(collections, "good")).toBe(null);
    }
});
