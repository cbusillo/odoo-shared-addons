from unittest.mock import Mock, patch

from odoo import Command
from odoo.tests import HttpCase, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPrinterPreferences(HttpCase):
    browser_size = "390x844"

    def test_mobile_rtl_preferences_keeps_unsaved_row_during_discovery(self) -> None:
        lang = self.env["res.lang"]._activate_lang("ar_001")
        person = self.env["res.users"].create(
            {
                "name": "Printer preferences fixture",
                "login": "printer-preferences-fixture",
                "lang": lang.code,
                "group_ids": [Command.set([self.env.ref("base.group_user").id])],
            }
        )
        contact_action = self.env.ref("base.action_partner_form")
        paper = self.env["report.paperformat"].create(
            {"name": "Fixture stock", "format": "custom", "page_width": 51, "page_height": 26}
        )
        client = Mock()
        client.printers.return_value = [{"id": 490, "name": "Fixture label printer", "computer": {"name": "Desk"}}]

        def close_saved_preferences(_user: object) -> dict:
            return {"type": "ir.actions.act_window_close"}

        with (
            patch.object(type(self.env["printnode.routing"]), "_client", return_value=client),
            patch.object(type(person), "preference_save", close_saved_preferences),
        ):
            self.browser_js(
                f"/odoo/action-{contact_action.id}/{person.partner_id.id}",
                """
                (async () => {
                    const { _t } = odoo.loader.modules.get("@web/core/l10n/translation");
                    const query = (selector) => document.querySelector(selector);
                    const byText = (selector, text) =>
                        [...document.querySelectorAll(selector)].find((item) => item.textContent.includes(text));
                    async function waitFor(condition) {
                        for (let attempt = 0; attempt < 300; attempt++) {
                            const value = condition();
                            if (value) {
                                return value;
                            }
                            await new Promise((resolve) => setTimeout(resolve, 100));
                        }
                        throw new Error(`Timed out waiting for ${condition}`);
                    }
                    const click = async (selector) => (await waitFor(() => query(selector))).click();
                    async function openPrinters() {
                        await click("button.o_mobile_menu_toggle");
                        const items = ".o_user_menu_mobile a";
                        const preferences = await waitFor(() => byText(items, _t("My Preferences")));
                        if (byText(items, _t("My printers"))) {
                            throw new Error("The separate printer menu item is still present");
                        }
                        preferences.click();
                        await click('button[name="printnode_printers"]');
                    }
                    await openPrinters();
                    if (getComputedStyle(document.body).direction !== "rtl" || innerWidth !== 390) {
                        throw new Error("Expected a phone-width RTL view");
                    }
                    const rows = '.o_field_widget[name="printnode_preference_ids"]';
                    await click(`${rows} .o_field_x2many_list_row_add button`);
                    const selectFixture = async (field, text) => {
                        await click(`${rows} .o_field_widget[name="${field}"] input`);
                        const pickerCards = ".o_select_create_dialog_content .o_kanban_record";
                        (await waitFor(() => byText(pickerCards, text))).click();
                        await waitFor(() => !query(".o_select_create_dialog_content"));
                    };
                    await selectFixture("paperformat_id", "Fixture stock");
                    await click("button.o_printnode_find_printers");
                    await click(".o_notification .o_notification_close");
                    const row = `${rows} .o_data_row`;
                    if (!byText(row, "Fixture stock") && !query(`${row} input`)?.value.includes("Fixture stock")) {
                        throw new Error("Discovery lost the unsaved paper choice");
                    }
                    await click(`${row} [name="printer_id"]`);
                    await selectFixture("printer_id", "Fixture label printer");
                    const printerInput = `${row} .o_field_widget[name="printer_id"] input`;
                    await waitFor(() => query(printerInput)?.value.includes("Fixture label printer"));
                    await click('button[name="printnode_printers"]');
                    await waitFor(() => !query(printerInput) && byText(row, "Fixture label printer"));
                    const save = '.o_dialog:not(.o_inactive_modal) button[name="preference_save"]';
                    const saveButton = await waitFor(() => query(`${save}:enabled`));
                    saveButton.focus();
                    saveButton.click();
                    await waitFor(() => {
                        const invalid = document.querySelectorAll(".o_dialog .o_field_invalid, .o_dialog .o_invalid_cell");
                        if (invalid.length) {
                            const names = [...invalid].map((element) => element.closest("[name]")?.getAttribute("name"));
                            throw new Error(`Preferences could not save fields: ${names.join(", ")}`);
                        }
                        return !query(save);
                    });
                    await openPrinters();
                    await waitFor(() => {
                        const savedRow = byText(row, "Fixture label printer");
                        const bounds = savedRow?.getBoundingClientRect();
                        return bounds && bounds.left >= 0 && bounds.right <= innerWidth;
                    });
                    console.log("test successful");
                })().catch((error) => console.error(error.message));
                """,
                ready="Boolean(document.querySelector('.o_form_view'))",
                login=person.login,
                timeout=120,
            )
        client.printers.assert_called_once_with()
        preference = person.printnode_preference_ids
        self.assertEqual(preference.paperformat_id, paper)
        self.assertEqual(preference.printer_id.external_id, 490)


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
