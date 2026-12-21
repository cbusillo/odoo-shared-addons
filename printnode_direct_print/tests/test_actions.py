from odoo import Command
from odoo.tests import HttpCase, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPersonalPrintersAction(HttpCase):
    def test_user_menu_opens_empty_personal_list_and_new_preference(self) -> None:
        person = (
            self.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": "Printer menu fixture",
                    "login": "printer-menu-fixture",
                    "group_ids": [Command.set([self.env.ref("base.group_user").id])],
                }
            )
        )
        self.browser_js(
            "/odoo",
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
                (await waitFor("button.o_user_menu")).click();
                (await waitFor('[data-menu="my_printers"]')).click();
                await waitFor(".o_list_view");
                if (document.querySelector(".o_data_row")) {
                    throw new Error("A new user's personal printers must start empty");
                }
                await waitFor('.o_list_view button[name="%(discover_printers)d"]');
                (await waitFor(".o_list_button_add")).click();
                await waitFor('.o_form_view .o_field_widget[name="paperformat_id"]');
                await waitFor('.o_form_view .o_field_widget[name="printer_id"]');
                console.log("test successful");
            })();
            """.replace("%(discover_printers)d", str(self.env.ref("printnode_direct_print.discover_printers").id)),
            login=person.login,
            timeout=120,
        )


@tagged("post_install", "-at_install")
class TestPrintMenuBindings(TransactionCase):
    def test_only_direct_pdf_bindings_are_marked(self) -> None:
        model = self.env.ref("base.model_res_partner")
        direct_pdf, ordinary_pdf, direct_html = self.env["ir.actions.report"].create(
            [
                {
                    "name": name,
                    "model": model.model,
                    "binding_model_id": model.id,
                    "report_name": "printnode_direct_print.fixture",
                    "report_type": report_type,
                    "printnode_direct": direct,
                }
                for name, report_type, direct in (
                    ("Direct PDF", "qweb-pdf", True),
                    ("Ordinary PDF", "qweb-pdf", False),
                    ("Direct HTML", "qweb-html", True),
                )
            ]
        )
        menu = self.env["ir.actions.actions"].with_user(self.env.ref("base.user_admin")).get_bindings(model.model)
        reports = {item["id"]: item for item in menu["report"]}
        self.assertTrue(reports[direct_pdf.id]["printnode_direct"])
        self.assertNotIn("printnode_direct", reports[ordinary_pdf.id])
        self.assertNotIn("printnode_direct", reports[direct_html.id])
