from odoo import Command
from odoo.tests import HttpCase, tagged

PRESS_AND_CLICK = """
(async () => {
    async function waitFor(check, what) {
        for (let attempt = 0; attempt < 300; attempt++) {
            const found = check();
            if (found) {
                return found;
            }
            await new Promise((resolve) => setTimeout(resolve, 100));
        }
        throw new Error(`Missing ${what} on ${location.href}`);
    }
    const find = (selector) => waitFor(() => document.querySelector(selector), selector);
    (await find(".o_data_row .o_field_widget[name='label']")).closest("td").click();
    (await find(".o_account_label_text textarea")).focus();
    const arrow = await find(".o_account_label_text button[name='internal_link']");
    const pressed = arrow.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true, button: 0 }));
    if (pressed) {
        throw new Error("Pressing the product arrow must not move focus out of the description");
    }
    arrow.click();
    await waitFor(
        () => document.querySelector(".o_breadcrumb .active")?.textContent.includes("Arrow fixture product"),
        "the product form"
    );
    console.log("test successful");
})();
"""


@tagged("post_install", "-at_install")
class TestProductLink(HttpCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.env.ref("base.user_admin").tour_enabled = False
        cls.product = cls.env["product.product"].create({"name": "Arrow fixture product", "sale_ok": True})
        cls.partner = cls.env["res.partner"].create({"name": "Arrow fixture customer"})

    def test_invoice_line_arrow_keeps_focus_and_opens_the_product(self) -> None:
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner.id,
                "invoice_line_ids": [Command.create({"product_id": self.product.id, "price_unit": 10})],
            }
        )
        self.browser_js(f"/odoo/action-account.action_move_out_invoice_type/{invoice.id}", PRESS_AND_CLICK, login="admin")

    def test_order_line_arrow_keeps_focus_and_opens_the_product(self) -> None:
        order = self.env["sale.order"].create(
            {
                "partner_id": self.partner.id,
                "order_line": [Command.create({"product_id": self.product.id})],
            }
        )
        self.browser_js(f"/odoo/action-sale.action_quotations_with_onboarding/{order.id}", PRESS_AND_CLICK, login="admin")
