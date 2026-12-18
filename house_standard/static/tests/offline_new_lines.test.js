import { expect, runAllTimers, test } from "@odoo/hoot";
import "@house_standard/offline_new_lines";
import {
    contains,
    defineModels,
    fields,
    mockService,
    models,
    mountView,
    onRpc,
} from "@web/../tests/web_test_helpers";

class Transfer extends models.Model {
    name = fields.Char();
    line_ids = fields.One2many({ relation: "transfer.line", relation_field: "transfer_id" });
}

class TransferLine extends models.Model {
    _name = "transfer.line";
    name = fields.Char();
    transfer_id = fields.Many2one({ relation: "transfer" });
}

defineModels([Transfer, TransferLine]);

test("a new record with lines that loses its connection on save still saves its lines", async () => {
    let offline = false;
    const saved = [];
    mockService("notification", { add: (message) => expect.step(String(message)) });
    onRpc("/*", (request) => {
        const route = new URL(request.url).pathname;
        if (offline) {
            return new Response("", { status: 502 });
        }
        if (route.endsWith("/web_save_offline")) {
            expect.step("queued offline");
        }
    });
    onRpc("transfer", "web_save", ({ args }) => {
        saved.push(args[1].line_ids);
    });
    await mountView({
        type: "form",
        resModel: "transfer",
        arch: `<form><field name="name"/><field name="line_ids"><list editable="bottom"><field name="name"/></list></field></form>`,
    });
    await contains(".o_field_x2many_list_row_add a").click();
    await contains(".o_data_row [name=name] input").edit("Bezel");

    offline = true;
    await contains(".o_form_button_save").click();
    expect.verifySteps([
        "Odoo lost its connection, so this wasn't saved. Keep this page open and save again when Odoo is back.",
    ]);

    offline = false;
    await runAllTimers();
    await contains(".o_data_row [name=name]").click();
    await contains(".o_data_row [name=name] input").edit("Back cover");
    await contains(".o_form_button_save").click();

    expect.verifySteps([]);
    expect(saved.at(-1)).toEqual([[0, saved.at(-1)[0][1], { name: "Back cover" }]]);
});
