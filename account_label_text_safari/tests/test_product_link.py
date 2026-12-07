from odoo import Command
from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestProductLink(HttpCase):
    def test_pressing_the_product_arrow_keeps_focus_and_opens_the_product(self) -> None:
        product = self.env["product.product"].create({"name": "Arrow fixture product"})
        partner = self.env["res.partner"].create({"name": "Arrow fixture customer"})
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": partner.id,
                "invoice_line_ids": [Command.create({"product_id": product.id, "price_unit": 10})],
            }
        )
        self.browser_js(
            f"/odoo/action-account.action_move_out_invoice_type/{invoice.id}",
            """
            (async () => {
                async function waitFor(selector) {
                    for (let attempt = 0; attempt < 300; attempt++) {
                        const element = document.querySelector(selector);
                        if (element) {
                            return element;
                        }
                        await new Promise((resolve) => setTimeout(resolve, 100));
                    }
                    throw new Error(`Missing ${selector}`);
                }
                (await waitFor(".o_field_x2many_list .o_data_row td[name='name']")).click();
                const textarea = await waitFor(".o_account_label_text textarea");
                textarea.focus();
                const arrow = await waitFor(".o_account_label_text button[name='internal_link']");
                const pressed = arrow.dispatchEvent(
                    new MouseEvent("mousedown", { bubbles: true, cancelable: true, button: 0 })
                );
                if (pressed) {
                    throw new Error("Pressing the product arrow must not move focus out of the description");
                }
                arrow.click();
                const title = await waitFor(".o_form_view .o_field_widget[name='name'] input, .o_form_view .o_field_widget[name='name'] textarea");
                if (!title.value.includes("Arrow fixture product")) {
                    throw new Error(`The arrow opened ${title.value} instead of the product`);
                }
                console.log("test successful");
            })();
            """,
            ready="odoo.isReady",
            login="admin",
        )
