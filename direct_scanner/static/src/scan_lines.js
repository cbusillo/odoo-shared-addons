import { _t } from "@web/core/l10n/translation";
import { HOLD_FOR_REVIEW, keepsEveryScan } from "./direct_scanner_plugin";
import { ScanTally } from "./scan_tally";

/**
 * @typedef {{ id: number, display_name: string, uom_id: number, uom_name?: string }} ScannedPart
 * @typedef {{ lines: string, quantity: string, unit: string, part: ScannedPart, isInstant?: boolean }} LineTarget
 *   With `isInstant`, the piece goes to the form's tally at once, asking the server nothing; the form gets the
 *   whole tally in one update before it saves. Show the tally with a lines field made by `withScanTally`.
 */

/**
 * @param {import("./screen_scans").ScreenScan} scan
 * @param {LineTarget} target
 * @returns {Promise<string | boolean | void>}
 */
export async function addOneToLines({ root, scanner, isStillOpen }, target) {
    const { part, quantity } = target;
    const list = root.data[target.lines];
    if (!list) {
        return false;
    }
    if (!isStillOpen()) {
        return movedOn(scanner);
    }
    if (list.editedRecord && !(await list.leaveEditMode())) {
        scanner.warn(_t("Finish the line you're on, then scan again."));
        return;
    }
    if (list.count > list.records.length) {
        await list.load({ limit: list.count, offset: 0 });
    }
    if (!isStillOpen()) {
        return movedOn(scanner);
    }
    const isForPart = ({ data }) => data.product_id?.id === part.id;
    const [line, ...others] = list.records.filter(isForPart);
    const tally = target.isInstant ? ScanTally.of(root) : null;
    if (!line) {
        return tally ? addToTally(tally, null, target) : addLine(list, target);
    }
    if (!others.length) {
        return addOne(scanner, line, target, tally);
    }
    scanner.ask(
        _t("%s is on more than one line. Which one gets 1 more?", part.display_name),
        [line, ...others].map((choice) => ({
            label: _t("Line %(number)s, quantity %(quantity)s", {
                number: list.records.indexOf(choice) + 1,
                quantity: choice.data[quantity],
            }),
            onChoose: () =>
                isStillOpen() && list.records.includes(choice) && isForPart(choice)
                    ? addOne(scanner, choice, target, tally)
                    : scanner.warn(_t("That line changed before you chose it. Scan again.")),
        }))
    );
}

function movedOn(scanner) {
    if (keepsEveryScan()) {
        return HOLD_FOR_REVIEW;
    }
    scanner.warn(_t("You moved on before Odoo used that code. Scan again."));
}

async function addLine(list, { part, quantity, unit }) {
    const line = await list.addNewRecord({ position: "bottom", mode: "readonly" });
    await line.update({ product_id: { id: part.id, display_name: part.display_name } });
    const ownUnit = unit in line.data ? { [unit]: { id: part.uom_id } } : {};
    await line.update({ ...ownUnit, [quantity]: 1 });
    return lineResult(line, quantity, part);
}

function addToTally(tally, line, target) {
    tally.add({ line, part: target.part, target });
    return _t("%(part)s: %(quantity)s", {
        part: target.part.display_name,
        quantity: tally.countFor({ line, part: target.part, target }),
    });
}

async function addOne(scanner, line, target, tally) {
    const { part, quantity, unit } = target;
    const lineUnit = line.data[unit];
    if (lineUnit && lineUnit.id !== part.uom_id) {
        scanner.warn(
            _t("%(part)s is counted in %(unit)s here. Change the quantity yourself.", {
                part: part.display_name,
                unit: lineUnit.display_name,
            })
        );
        return;
    }
    if (tally) {
        return addToTally(tally, line, target);
    }
    await line.update({ [quantity]: line.data[quantity] + 1 });
    return lineResult(line, quantity, part);
}

function lineResult(line, quantity, part) {
    return _t("%(part)s: %(quantity)s", {
        part: part.display_name,
        quantity: line.data[quantity],
    });
}
