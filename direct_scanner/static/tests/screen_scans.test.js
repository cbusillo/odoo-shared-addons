import { animationFrame, expect, queryAllTexts, test } from "@odoo/hoot";
import { addOneToLines } from "@direct_scanner/scan_lines";
import {
    contains,
    defineModels,
    fields,
    getService,
    models,
    mountWithCleanup,
    onRpc,
} from "@web/../tests/web_test_helpers";
import { registry } from "@web/core/registry";
import { WebClient } from "@web/webclient/webclient";
import { FakeScanner, useFakeHid } from "./fake_scanner";

const PIECE = 1;
const CARTON = 2;
const KEYBOARD = { id: 1, display_name: "Keyboard", uom_id: PIECE };
const SCREEN = { id: 2, display_name: "Screen", uom_id: PIECE };
const PARTS = { KEYBOARD, SCREEN };

class Part extends models.Model {
    _name = "part";
    name = fields.Char();
    _records = [
        { id: 1, name: "Keyboard" },
        { id: 2, name: "Screen" },
    ];
}

class Unit extends models.Model {
    _name = "unit";
    name = fields.Char();
    _records = [
        { id: PIECE, name: "Piece" },
        { id: CARTON, name: "Carton" },
    ];
}

class Line extends models.Model {
    _name = "line";
    product_id = fields.Many2one({ relation: "part", required: true });
    uom_id = fields.Many2one({ relation: "unit" });
    quantity = fields.Float({ default: 12 });
    _records = [
        { id: 1, product_id: 1, uom_id: PIECE, quantity: 5 },
        { id: 2, product_id: 1, uom_id: PIECE, quantity: 7 },
        { id: 3, product_id: 1, uom_id: CARTON, quantity: 2 },
        { id: 4, product_id: 2, uom_id: PIECE, quantity: 9 },
    ];
}

class Order extends models.Model {
    _name = "order";
    part_id = fields.Many2one({ relation: "part" });
    note = fields.Char();
    line_ids = fields.One2many({ relation: "line" });
    _records = [
        { id: 1, line_ids: [1] },
        { id: 2, line_ids: [1, 2] },
        { id: 3, line_ids: [3] },
        { id: 4, line_ids: [4, 1] },
    ];
    _views = {
        form: `<form>
            <field name="part_id"/><field name="note"/>
            <field name="line_ids"><list editable="bottom" limit="1">
                <field name="product_id"/><field name="uom_id"/><field name="quantity"/>
            </list></field>
        </form>`,
    };
}
defineModels([Part, Unit, Line, Order]);

async function openOrder(resId) {
    registry.category("direct_scanner.screens").add(
        "order/form",
        async (scan) => {
            const part = PARTS[scan.code];
            return part
                ? addOneToLines(scan, { lines: "line_ids", quantity: "quantity", part })
                : false;
        },
        { force: true }
    );
    onRpc("direct.scanner", "find_for_field", ({ args: [relation, code] }) =>
        relation === "part" && PARTS[code] ? { ...PARTS[code], fits: code !== "SCREEN" } : null
    );
    onRpc("direct.scanner", "find", ({ args }) => {
        expect.step(`find ${args[0]}`);
        return [];
    });
    const scanner = new FakeScanner();
    useFakeHid({ allowed: [scanner] });
    await mountWithCleanup(WebClient);
    await getService("action").doAction({
        type: "ir.actions.act_window",
        res_model: "order",
        res_id: resId,
        views: [[false, "form"]],
    });
    return async (code) => {
        scanner.scan(code);
        await animationFrame();
        await animationFrame();
        await animationFrame();
    };
}

function lines() {
    return queryAllTexts("[name=line_ids] .o_data_row").map((text) => text.split(/\s+/).join(" "));
}

test.tags("desktop");
test("a part on the order gets 1 more, and typing in another field carries on", async () => {
    const scan = await openOrder(1);
    await contains("[name=note] input").edit("half", { confirm: false });
    await scan("KEYBOARD");
    expect(lines()).toEqual(["Keyboard Piece 6.00"]);
    expect(".o_notification:contains(Keyboard: 6)").toHaveCount(1);
    expect("[name=note] input").toHaveValue("half");
    expect("[name=note] input").toBeFocused();
});

test.tags("desktop");
test("a part that isn't on the order gets a line for 1 piece, not the default quantity", async () => {
    const scan = await openOrder(1);
    await scan("SCREEN");
    await scan("SCREEN");
    expect(lines().at(-1)).toBe("Screen Piece 2.00");
    expect(lines()).toHaveLength(2);
});

test.tags("desktop");
test("a part whose line is on another page still gets 1 more there", async () => {
    const scan = await openOrder(4);
    expect(lines()).toEqual(["Screen Piece 9.00"]);
    await scan("KEYBOARD");
    expect(lines()).toEqual(["Screen Piece 9.00", "Keyboard Piece 6.00"]);
});

test.tags("desktop");
test("a part on two lines asks which one", async () => {
    const scan = await openOrder(2);
    await scan("KEYBOARD");
    expect(lines()).toEqual(["Keyboard Piece 5.00", "Keyboard Piece 7.00"]);
    await contains(".o_notification_buttons button:contains(Line 2)").click();
    await animationFrame();
    expect(lines()).toEqual(["Keyboard Piece 5.00", "Keyboard Piece 8.00"]);
});

test.tags("desktop");
test("a line counted in cartons is left alone", async () => {
    const scan = await openOrder(3);
    await scan("KEYBOARD");
    expect(lines()).toEqual(["Keyboard Carton 2.00"]);
    expect(".o_notification:contains(Carton)").toHaveCount(1);
});

test.tags("desktop");
test("an empty part field with the cursor takes the part instead of the lines", async () => {
    const scan = await openOrder(1);
    await contains("[name=part_id] input").click();
    await scan("KEYBOARD");
    expect("[name=part_id] input").toHaveValue("Keyboard");
    expect(lines()).toEqual(["Keyboard Piece 5.00"]);
    await scan("KEYBOARD");
    expect("[name=part_id] input").toHaveValue("Keyboard");
    expect(lines()).toEqual(["Keyboard Piece 6.00"]);
});

test.tags("desktop");
test("a part the field doesn't allow is refused with a reason", async () => {
    const scan = await openOrder(1);
    await contains("[name=part_id] input").click();
    await scan("SCREEN");
    expect("[name=part_id] input").toHaveValue("");
    expect(".o_notification:contains(in this field)").toHaveCount(1);
    expect(lines()).toEqual(["Keyboard Piece 5.00"]);
});

test.tags("desktop");
test("scans in a new line fill it, and the next part gets its own line", async () => {
    const scan = await openOrder(1);
    await contains("[name=line_ids] .o_field_x2many_list_row_add button").click();
    await contains("[name=line_ids] .o_selected_row [name=product_id] input").click();
    await scan("KEYBOARD");
    expect("[name=line_ids] .o_selected_row [name=product_id] input").toHaveValue("Keyboard");
    await scan("SCREEN");
    expect(lines().at(-1)).toBe("Screen Piece 1.00");
});

test.tags("desktop");
test("a code the screen can't use is looked up", async () => {
    const scan = await openOrder(1);
    await scan("1G07C02");
    expect.verifySteps(["find 1G07C02"]);
    expect(lines()).toEqual(["Keyboard Piece 5.00"]);
});
