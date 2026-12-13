import { expect, test } from "@odoo/hoot";
import { KeyboardScanDetector } from "@direct_scanner/keyboard_scans";

function typeAt(keys, gapMs, { detector = new KeyboardScanDetector(), startAt = 0 } = {}) {
    return keys.map((key, index) => detector.add({ key }, startAt + index * gapMs)).at(-1);
}

test("a code typed at scanner speed and ended with Enter or Tab is a keyboard scan", () => {
    expect(typeAt(["1", "G", "0", "7", "Enter"], 5)).toBe(true);
    expect(typeAt(["P", "A", "R", "T", "Tab"], 30)).toBe(true);
    expect(typeAt(["Shift", "A", "Shift", "B", "C", "D", "Enter"], 2)).toBe(true);
});

test("typing by hand, a short code or a shortcut is not a keyboard scan", () => {
    expect(typeAt(["1", "G", "0", "7", "Enter"], 31)).toBe(false);
    expect(typeAt(["1", "G", "0", "Enter"], 5)).toBe(false);
    expect(typeAt(["A", "B", "ArrowLeft", "C", "D", "Enter"], 5)).toBe(false);
    const detector = new KeyboardScanDetector();
    for (const key of ["A", "B", "C", "D"]) {
        detector.add({ key, metaKey: true }, 0);
    }
    expect(detector.add({ key: "Enter" }, 0)).toBe(false);
});

test("a pause before the code starts over, so a scan after typing still counts", () => {
    const detector = new KeyboardScanDetector();
    detector.add({ key: "n" }, 0);
    detector.add({ key: "o" }, 200);
    expect(typeAt(["1", "G", "0", "7", "Enter"], 5, { detector, startAt: 1000 })).toBe(true);
});
