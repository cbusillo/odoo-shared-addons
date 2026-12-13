import { _t } from "@web/core/l10n/translation";

/**
 * @typedef {{ id: number, display_name: string, uom_id: number }} ScannedPart
 * @typedef {{ lines: string, quantity: string, unit: string, part: ScannedPart }} LineTarget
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
    if (!(await list.leaveEditMode())) {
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
    if (!line) {
        return addLine(list, target);
    }
    if (!others.length) {
        return addOne(scanner, line, target);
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
                    ? addOne(scanner, choice, target)
                    : scanner.warn(_t("That line changed before you chose it. Scan again.")),
        }))
    );
}

function movedOn(scanner) {
    scanner.warn(_t("You moved on before Odoo used that code. Scan again."));
}

async function addLine(list, { part, quantity, unit }) {
    const line = await list.addNewRecord({ position: "bottom", mode: "readonly" });
    await line.update({ product_id: { id: part.id, display_name: part.display_name } });
    const ownUnit = unit in line.data ? { [unit]: { id: part.uom_id } } : {};
    await line.update({ ...ownUnit, [quantity]: 1 });
    return lineResult(line, quantity, part);
}

async function addOne(scanner, line, { part, quantity, unit }) {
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
    await line.update({ [quantity]: line.data[quantity] + 1 });
    return lineResult(line, quantity, part);
}

function lineResult(line, quantity, part) {
    return _t("%(part)s: %(quantity)s", {
        part: part.display_name,
        quantity: line.data[quantity],
    });
}
