import { signal } from "@odoo/owl";
import { x2ManyCommands } from "@web/core/orm_plugin";

const tallies = new WeakMap();

/**
 * Pieces scanned onto a form's lines and not yet handed to the form. Adding one changes nothing on
 * the record and asks the server nothing, so the count shows at once. The whole tally is handed to
 * the record in one update when Odoo asks fields for their changes, before a save or leaving.
 */
export class ScanTally {
    /** @type {import("@odoo/owl").Signal<{ key: string, part: object, line: object | null, target: object }[]>} */
    pieces = signal([]);

    /** @param {object} root the form's record */
    static of(root) {
        if (!tallies.has(root)) {
            tallies.set(root, new ScanTally(root));
        }
        return tallies.get(root);
    }

    constructor(root) {
        this.root = root;
    }

    /** @private */
    set(pieces) {
        this.pieces.set(pieces);
        this.root.model.bus.trigger("FIELD_IS_DIRTY", pieces.length > 0);
    }

    /** @param {{ line: object | null, part: object, target: object }} piece */
    add(piece) {
        this.set([...this.pieces(), { ...piece, key: keyOf(piece.line, piece.part) }]);
    }

    /** @returns {object | undefined} the piece taken back */
    undoLast() {
        const pieces = this.pieces();
        const last = pieces.at(-1);
        this.set(pieces.slice(0, -1));
        return last;
    }

    clear() {
        this.set([]);
    }

    /** How many pieces wait for each line or new part, in the order they were first scanned. */
    get groups() {
        const groups = new Map();
        for (const piece of this.pieces()) {
            const group = groups.get(piece.key) || { ...piece, count: 0 };
            group.count++;
            groups.set(piece.key, group);
        }
        return [...groups.values()];
    }

    /** How many pieces a line or a new part shows, with those waiting for it. */
    countFor({ line, part, target }) {
        const key = keyOf(line, part);
        const waiting = this.pieces().filter((piece) => piece.key === key).length;
        return (line ? line.data[target.quantity] : 0) + waiting;
    }

    /**
     * Hands every waiting piece to the record in one update, so the whole tally costs one onchange.
     * Odoo asks for it before it saves, discards, leaves or checks whether the record changed.
     */
    async commit() {
        const groups = this.groups;
        if (!groups.length) {
            return;
        }
        const changes = {};
        const unsavedLines = [];
        for (const { line, part, count, target } of groups) {
            const { lines, quantity, unit } = target;
            const list = this.root.data[lines];
            changes[lines] ||= [];
            if (line && list.records.includes(line)) {
                if (line.isNew) {
                    unsavedLines.push([line, { [quantity]: line.data[quantity] + count }]);
                } else {
                    changes[lines].push(
                        x2ManyCommands.update(line.resId, { [quantity]: line.data[quantity] + count })
                    );
                }
                continue;
            }
            const ownUnit =
                unit in list.activeFields && part.uom_name
                    ? { [unit]: { id: part.uom_id, display_name: part.uom_name } }
                    : {};
            changes[lines].push(
                x2ManyCommands.create(false, {
                    product_id: { id: part.id, display_name: part.display_name },
                    ...ownUnit,
                    [quantity]: count,
                })
            );
        }
        this.clear();
        await this.root.update(changes);
        for (const [line, lineChanges] of unsavedLines) {
            await line.update(lineChanges);
        }
    }
}

export function keyOf(line, part) {
    return line ? `line:${line.id}` : `part:${part.id}`;
}
