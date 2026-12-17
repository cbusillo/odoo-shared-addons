import { animationFrame, beforeEach, expect, queryAllTexts, test } from "@odoo/hoot";
import { Component, useProps, xml } from "@odoo/owl";
import { addOneToLines } from "@direct_scanner/scan_lines";
import { withDirectScans, withScanFill, withScanTally } from "@direct_scanner/screen_scans";
import {
    contains,
    defineModels,
    fields,
    getService,
    models,
    mountWithCleanup,
    onRpc,
} from "@web/../tests/web_test_helpers";
import { Domain } from "@web/core/domain";
import { registry } from "@web/core/registry";
import { charField } from "@web/views/fields/char/char_field";
import { Many2One, computeM2OProps } from "@web/views/fields/many2one/many2one";
import { buildM2OFieldDescription, many2OneFieldProps } from "@web/views/fields/many2one/many2one_field";
import { x2ManyField } from "@web/views/fields/x2many/x2many_field";
import { formView } from "@web/views/form/form_view";
import { listView } from "@web/views/list/list_view";
import { WebClient } from "@web/webclient/webclient";
import { FakeScanner, useFakeHid } from "./fake_scanner";

const PIECE = 1;
const CARTON = 2;
const KEYBOARD = { id: 1, display_name: "Keyboard", uom_id: PIECE, uom_name: "Piece" };
const SCREEN = { id: 2, display_name: "Screen", uom_id: PIECE, uom_name: "Piece" };
const PARTS = { KEYBOARD, SCREEN };
let lookup;

beforeEach(() => {
    lookup = null;
});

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
    other_part_id = fields.Many2one({ relation: "part" });
    supplier_id = fields.Many2one({ relation: "unit" });
    note = fields.Char();
    line_ids = fields.One2many({ relation: "line" });
    _records = [
        { id: 1, line_ids: [1] },
        { id: 2, line_ids: [1, 2] },
        { id: 3, line_ids: [3] },
        { id: 4, line_ids: [4, 1] },
    ];
    _views = {
        form: `<form js_class="test_scanned_order">
            <field name="part_id" widget="direct_scanner_many2one" domain="[('id', '!=', 2)]"/>
            <field name="other_part_id" widget="test_scan_wrapped_part"/><field name="supplier_id"/><field name="note"/>
            <field name="line_ids"><list editable="bottom" limit="1">
                <field name="product_id" widget="direct_scanner_many2one"/><field name="uom_id"/><field name="quantity"/>
            </list></field>
        </form>`,
        "form,2": `<form><field name="part_id"/><field name="line_ids"><list><field name="product_id"/></list></field></form>`,
        "form,3": `<form js_class="test_instant_order">
            <field name="note"/>
            <field name="line_ids" widget="test_scan_tally"><list editable="bottom">
                <field name="product_id"/><field name="uom_id"/><field name="quantity"/>
            </list></field>
        </form>`,
        list: `<list js_class="test_scanned_orders"><field name="note"/></list>`,
    };
}
defineModels([Part, Unit, Line, Order]);

/** Another product's many2one input, with its own way of taking a value. */
class TaggedMany2One extends Many2One {
    update(value) {
        expect.step(`tagged ${value.display_name}`);
        return super.update(value);
    }
}

/** Another product's many2one widget, such as account_product_field: its Many2One inside its own template. */
class WrappedPart extends Component {
    static template = xml`<div class="o_test_wrapped_part"><Many2One t-props="this.m2oProps"/></div>`;
    static components = { Many2One: TaggedMany2One };
    props = useProps(many2OneFieldProps);

    get m2oProps() {
        return computeM2OProps(this.props);
    }
}
registry.category("fields").add("test_scan_wrapped_part", withScanFill(buildM2OFieldDescription(WrappedPart)));

registry.category("views").add(
    "test_scanned_order",
    withDirectScans(formView, async (scan) => {
        await lookup;
        const part = PARTS[scan.code];
        return part
            ? addOneToLines(scan, {
                  lines: "line_ids",
                  quantity: "quantity",
                  unit: "uom_id",
                  part,
              })
            : false;
    })
);
registry.category("views").add(
    "test_instant_order",
    withDirectScans(formView, (scan) => {
        const part = PARTS[scan.code];
        return part
            ? addOneToLines(scan, { lines: "line_ids", quantity: "quantity", unit: "uom_id", part, isInstant: true })
            : false;
    })
);
registry.category("fields").add("test_scan_tally", withScanTally(x2ManyField));
class OrderListModel extends listView.Model {
    kind = "orders";
}
registry.category("views").add(
    "test_scanned_orders",
    withDirectScans({ ...listView, Model: OrderListModel }, ({ controller, root, code }) =>
        PARTS[code] && controller.model.root === root
            ? `${code} in ${root.records.length} ${controller.model.kind} of ${controller.props.resModel}`
            : false
    )
);

async function openOrder(
    resId,
    { enabled = true, keepsScans = false, resIds = resId && [resId], view = [false, "form"] } = {}
) {
    onRpc("direct.scanner", "find_for_field", async ({ args: [relation, code, domain] }) => {
        await lookup;
        const part = relation === "part" && PARTS[code];
        return part ? { ...part, fits: new Domain(domain).contains(part) } : false;
    });
    onRpc("web_save", () => expect.step("saved"));
    onRpc("direct.scanner", "find", ({ args }) => {
        expect.step(`find ${args[0]}`);
        return [];
    });
    const scanner = new FakeScanner();
    useFakeHid({ allowed: [scanner], enabled, keepsScans });
    await mountWithCleanup(WebClient);
    await getService("action").doAction(
        {
            type: "ir.actions.act_window",
            res_model: "order",
            res_id: resId,
            views: [view],
        },
        { props: resIds ? { resIds } : {} }
    );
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
    expect.verifySteps([]);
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
    expect(".o_notification:contains(Scanned KEYBOARD)").toHaveCount(1);
    expect(lines()).toEqual(["Keyboard Piece 5.00"]);
    await scan("KEYBOARD");
    expect("[name=part_id] input").toHaveValue("Keyboard");
    expect(lines()).toEqual(["Keyboard Piece 6.00"]);
});

test.tags("desktop");
test("a scan meant for an empty field never changes the lines when the cursor moves on first", async () => {
    const scan = await openOrder(1);
    const { promise, resolve } = Promise.withResolvers();
    lookup = promise;
    await contains("[name=supplier_id] input").click();
    await scan("1G07C02");
    await contains("[name=part_id] input").click();
    await scan("KEYBOARD");
    await contains("[name=note] input").click();
    resolve();
    await animationFrame();
    await animationFrame();
    await animationFrame();
    expect("[name=part_id] input").toHaveValue("");
    expect(lines()).toEqual(["Keyboard Piece 5.00"]);
    expect(".o_notification:contains(You moved on)").toHaveCount(1);
    expect.verifySteps(["find 1G07C02"]);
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

test.tags("desktop");
test("an order opened during the lookup doesn't get the last order's part", async () => {
    const scan = await openOrder(1, { resIds: [1, 4] });
    await contains("[name=supplier_id] input").click();
    const { promise, resolve } = Promise.withResolvers();
    lookup = promise;
    await scan("KEYBOARD");
    await contains(".o_pager_next").click();
    expect(lines()).toEqual(["Screen Piece 9.00"]);
    resolve();
    await animationFrame();
    await animationFrame();
    expect(lines()).toEqual(["Screen Piece 9.00"]);
    expect(".o_notification:contains(You moved on)").toHaveCount(1);
    expect.verifySteps([]);
});

test.tags("desktop");
test("with Keep every scan, a part whose order was paged away during the lookup is held, not lost or added to the next", async () => {
    const scan = await openOrder(1, { resIds: [1, 4], keepsScans: true });
    const { promise, resolve } = Promise.withResolvers();
    lookup = promise;
    await scan("KEYBOARD");
    await contains(".o_pager_next").click();
    resolve();
    await animationFrame();
    await animationFrame();
    expect(lines()).toEqual(["Screen Piece 9.00"]);
    expect(".o_notification:contains(You moved on)").toHaveCount(0);
    expect(".o_menu_systray .o_direct_scanner_held_count").toHaveText("1");
    expect.verifySteps([]);
});

test.tags("desktop");
test("a part chosen by hand during the lookup stays", async () => {
    const scan = await openOrder(1);
    const { promise, resolve } = Promise.withResolvers();
    lookup = promise;
    await contains("[name=part_id] input").click();
    await scan("KEYBOARD");
    await contains("[name=note] input").click();
    resolve();
    await animationFrame();
    await animationFrame();
    expect("[name=part_id] input").toHaveValue("");
    expect(".o_notification:contains(Scan again)").toHaveCount(1);
});

test.tags("desktop");
test("a removed line can't be chosen from an old question", async () => {
    const scan = await openOrder(2);
    await scan("KEYBOARD");
    await contains("[name=line_ids] .o_data_row:eq(1) .o_list_record_remove button").click();
    await contains(".o_notification_buttons button:contains(Line 2)").click();
    await animationFrame();
    expect(lines()).toEqual(["Keyboard Piece 5.00"]);
    expect(".o_notification:contains(That line changed)").toHaveCount(1);
});

test.tags("desktop");
test("with the setting off, forms and part fields work without the scanner", async () => {
    const scan = await openOrder(1, { enabled: false });
    await contains("[name=part_id] input").click();
    await scan("KEYBOARD");
    expect("[name=part_id] input").toHaveValue("");
    expect(lines()).toEqual(["Keyboard Piece 5.00"]);
});

test("a widget that shows no many2one can't be made to take scans", () => {
    expect(() => withScanFill(charField)).toThrow(/shows no Many2One/);
});

test.tags("desktop");
test("another many2one widget made to take scans fills the same way, through its own input", async () => {
    const scan = await openOrder(1);
    await contains("[name=other_part_id] input").click();
    await scan("KEYBOARD");
    expect("[name=other_part_id] .o_test_wrapped_part input").toHaveValue("Keyboard");
    expect(lines()).toEqual(["Keyboard Piece 5.00"]);
    expect.verifySteps(["tagged Keyboard"]);
});

test.tags("desktop");
test("a form and a part field that don't take scans leave the code to the lookup", async () => {
    const scan = await openOrder(1, { view: [2, "form"] });
    await contains("[name=part_id] input").click();
    await scan("KEYBOARD");
    expect("[name=part_id] input").toHaveValue("");
    expect("[name=line_ids] .o_data_row").toHaveCount(1);
    expect.verifySteps(["find KEYBOARD"]);
});

test.tags("desktop");
test("a list made to take scans gets them, and leaves other codes to the lookup", async () => {
    onRpc("has_group", () => true);
    const scan = await openOrder(undefined, { view: [false, "list"] });
    await scan("KEYBOARD");
    expect(".o_notification:contains(KEYBOARD in 4 orders of order)").toHaveCount(1);
    await scan("1G07C02");
    expect.verifySteps(["find 1G07C02"]);
});

const TALLY = "[name=line_ids] .o_direct_scanner_tally";
const waiting = () => queryAllTexts(`${TALLY} .o_direct_scanner_tally_group`);

async function openInstantOrder(resId) {
    const scan = await openOrder(resId, { view: [3, "form"] });
    onRpc(({ method }) => {
        if (method !== "web_save") {
            expect.step(method);
        }
    });
    return scan;
}

// Chris's preview: ten scans took 7.7 seconds and 46 requests, waiting on an onchange for each.
test.tags("desktop");
test("instant scans show at once and ask the server nothing, then the form saves them in one go", async () => {
    const scan = await openInstantOrder(1);
    for (const code of ["KEYBOARD", "SCREEN", "KEYBOARD", "SCREEN", "KEYBOARD"]) {
        await scan(code);
    }
    expect.verifySteps([]);
    expect(waiting()).toEqual(["Keyboard +3 (8)", "Screen +2 (new line)"]);
    expect(lines()).toEqual(["Keyboard Piece 5.00"]);
    expect(".o_notification:contains(Keyboard: 8)").toHaveCount(1);
    await contains(".o_form_button_save").click();
    expect.verifySteps(["saved"]);
    expect(lines()).toEqual(["Keyboard Piece 8.00", "Screen Piece 2.00"]);
    expect(TALLY).toHaveCount(0);
});

test.tags("desktop");
test("Undo takes back the last scanned piece before it is saved", async () => {
    const scan = await openInstantOrder(1);
    await scan("KEYBOARD");
    await scan("SCREEN");
    await contains(`${TALLY} .o_direct_scanner_undo`).click();
    expect(waiting()).toEqual(["Keyboard +1 (6)"]);
    await contains(".o_form_button_save").click();
    expect.verifySteps(["saved"]);
    expect(lines()).toEqual(["Keyboard Piece 6.00"]);
});

test.tags("desktop");
test("discarding the form drops the pieces that weren't saved", async () => {
    const scan = await openInstantOrder(1);
    await scan("KEYBOARD");
    await contains(".o_form_button_cancel").click();
    expect(TALLY).toHaveCount(0);
    expect(lines()).toEqual(["Keyboard Piece 5.00"]);
    expect.verifySteps([]);
});

test("a field that doesn't show Odoo's x2many template can't show a scan tally", () => {
    expect(() => withScanTally(charField)).toThrow(/x2many template/);
});
