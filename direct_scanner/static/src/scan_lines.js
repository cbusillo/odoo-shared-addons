import { _t } from "@web/core/l10n/translation";

/**
 * @typedef {{ id: number, display_name: string, uom_id: number }} ScannedPart
 */

/**
 * @param {import("./screen_scans").ScreenScan} scan
 * @param {{ lines: string, quantity: string, part: ScannedPart }} target
 * @returns {Promise<string | void>}
 */
export async function addOneToLines({ controller, scanner }, { lines, quantity, part }) {
    const { root } = controller.model;
    const list = root.data[lines];
    if (!(await list.leaveEditMode())) {
        scanner.warn(_t("Finish the line you're on, then scan again."));
        return;
    }
    if (list.count > list.records.length) {
        await list.load({ limit: list.count, offset: 0 });
    }
    const [line, ...others] = list.records.filter(({ data }) => data.product_id?.id === part.id);
    if (!line) {
        return addLine(list, quantity, part);
    }
    if (!others.length) {
        return addOne(scanner, line, quantity, part);
    }
    scanner.ask(
        _t("%s is on more than one line. Which one gets 1 more?", part.display_name),
        [line, ...others].map((choice) => ({
            label: _t("Line %(number)s, quantity %(quantity)s", {
                number: list.records.indexOf(choice) + 1,
                quantity: choice.data[quantity],
            }),
            onChoose: () =>
                isStillOpen(controller, root) && addOne(scanner, choice, quantity, part),
        }))
    );
}

export function isStillOpen(controller, root) {
    return Boolean(controller.rootRef()?.isConnected) && controller.model.root === root;
}

async function addLine(list, quantity, part) {
    const line = await list.addNewRecord({ position: "bottom", mode: "readonly" });
    await line.update({ product_id: { id: part.id, display_name: part.display_name } });
    const unit = "uom_id" in line.data ? { uom_id: { id: part.uom_id } } : {};
    await line.update({ ...unit, [quantity]: 1 });
    return lineResult(line, quantity, part);
}

async function addOne(scanner, line, quantity, part) {
    const unit = line.data.uom_id;
    if (unit && unit.id !== part.uom_id) {
        scanner.warn(
            _t("%(part)s is counted in %(unit)s here. Change the quantity yourself.", {
                part: part.display_name,
                unit: unit.display_name,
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
