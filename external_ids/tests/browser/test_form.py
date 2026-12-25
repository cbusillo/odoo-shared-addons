import json

from odoo.tests import HttpCase, tagged

from ..fixtures.base import UnitTestCase


@tagged("post_install", "-at_install")
class TestExternalIdFormBrowser(UnitTestCase, HttpCase):
    def test_name_search_accepts_keyword_arguments_over_rpc(self) -> None:
        record = self.FixtureRecord.create({"name": "External ID search fixture"})
        system = self.ExternalSystem.create({"name": "RPC fixture", "code": "rpc_fixture"})
        record.set_external_id(system.code, "rpc-search-fixture")
        external_id = self.ExternalId.search([("system_id", "=", system.id)], limit=1)
        self.authenticate("admin", "admin")

        result = self.make_jsonrpc_request(
            "/web/dataset/call_kw/external.id/name_search",
            {
                "model": "external.id",
                "method": "name_search",
                "args": [],
                "kwargs": {"name": "rpc_fixture:rpc-search", "domain": [("id", "=", external_id.id)]},
            },
        )

        self.assertEqual(result, [[external_id.id, external_id.display_name]])

    def test_save_external_id_inline_and_open_from_button(self) -> None:
        record = self.FixtureRecord.create({"name": "Synthetic identity browser record"})
        system = self.ExternalSystem.create({"name": "Browser fixture", "code": "browser_fixture"})
        identity = "fixture-731"
        form = self.env["ir.ui.view"].create(
            {
                "name": "Browser fixture form",
                "model": record._name,
                "type": "form",
                "arch": '<form><sheet><div name="button_box"/><notebook>'
                '<page name="fixture_main" string="Fixture"><field name="name"/></page>'
                "</notebook></sheet></form>",
            }
        )
        self.env["ir.ui.view"].create(
            {
                "name": "Browser inherited page",
                "model": record._name,
                "inherit_id": form.id,
                "arch": '<notebook position="inside"><page name="fixture_inherited" string="Inherited">'
                '<field name="active"/></page></notebook>',
            }
        )
        action = self.env["ir.actions.act_window"].create(
            {
                "name": "Browser identity fixture",
                "res_model": record._name,
                "res_id": record.id,
                "view_mode": "form",
                "view_id": form.id,
            }
        )
        code = """
            (async () => {
                const waitFor = async (selector, matches = () => true) => {
                    for (let attempt = 0; attempt < 100; attempt++) {
                        const dialog = document.querySelector(".o_error_dialog");
                        if (dialog) throw new Error(dialog.textContent);
                        const node = Array.from(document.querySelectorAll(selector)).find(matches);
                        if (node) return node;
                        await new Promise(resolve => setTimeout(resolve, 100));
                    }
                    throw new Error(`Missing browser element: ${selector}`);
                };
                await waitFor('.o_form_view');
                (await waitFor('[name="fixture_inherited"]')).click();
                await waitFor('.o_field_widget[name="active"]');
                (await waitFor('[name="external_ids"]')).click();
                const tab = '.o_field_widget[name="external_ids"]';
                const addLine = await waitFor(`${tab} .o_field_x2many_list_row_add :is(button, a)`);
                if (document.querySelector(`${tab} th[data-name="res_model"]`)) {
                    throw new Error("Model column is visible");
                }
                addLine.click();
                (await waitFor(`${tab} [name="system_id"] input`)).click();
                (await waitFor(
                    `${tab} .o-autocomplete--dropdown-item a`,
                    option => option.textContent.trim() === SYSTEM,
                )).click();
                const input = await waitFor(`${tab} [name="external_id"] input`);
                input.value = IDENTITY;
                input.dispatchEvent(new Event("input", { bubbles: true }));
                input.dispatchEvent(new Event("change", { bubbles: true }));
                (await waitFor(".o_form_button_save")).click();
                const button = await waitFor(
                    'button[name="action_view_external_ids"]',
                    node => node.textContent.includes("1"),
                );
                await waitFor(`${tab} .o_data_row`, row => row.textContent.includes(IDENTITY));
                button.click();
                const rows = await waitFor('.o_list_view .o_data_row');
                if (!rows.textContent.includes(IDENTITY)) throw new Error('External identity action row missing');
                console.log('test successful');
            })().catch(error => console.error(error));
        """.replace("IDENTITY", json.dumps(identity)).replace("SYSTEM", json.dumps(system.name))
        self.browser_js(f"/odoo/action-{action.id}", code, login="admin", timeout=90)

        saved_identity = self.ExternalId.search([("system_id", "=", system.id), ("external_id", "=", identity)])
        self.assertEqual((saved_identity.res_model, saved_identity.res_id), (record._name, record.id))
