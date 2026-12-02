import json
from unittest.mock import patch

from odoo.tests import HttpCase, tagged
from odoo.tests.common import DEFAULT_SUCCESS_SIGNAL, ChromeBrowser, new_test_user


@tagged("-at_install", "post_install")
class TestDurationFormatBrowser(HttpCase):
    def test_staff_float_time_form_with_and_without_native_formatter(self) -> None:
        staff = new_test_user(self.env, login="house-duration-staff", groups="base.group_user,base.group_partner_manager")
        view = self.env["ir.ui.view"].create(
            {
                "name": "Synthetic duration form",
                "model": "res.partner",
                "arch": '<form><field name="partner_latitude" widget="float_time"/></form>',
            }
        )
        action = self.env["ir.actions.act_window"].create(
            {
                "name": "Synthetic duration form",
                "res_model": "res.partner",
                "view_mode": "form",
                "view_id": view.id,
                "context": "{'default_partner_latitude': 1.75}",
            }
        )
        for has_native_formatter in (False, True):
            with self.subTest(has_native_formatter=has_native_formatter):
                self._check_duration_form(action.id, staff.login, has_native_formatter)

    def _check_duration_form(self, action_id: int, login: str, has_native_formatter: bool) -> None:
        navigate_to = ChromeBrowser.navigate_to
        init_script = "window.nativeDurationFormat = Intl.DurationFormat;"
        if not has_native_formatter:
            init_script += "delete Intl.DurationFormat;"

        def navigate(browser: ChromeBrowser, url: str, wait_stop: bool = False) -> None:
            browser._websocket_request(
                "Page.addScriptToEvaluateOnNewDocument",
                params={"source": init_script},
            )
            navigate_to(browser, url, wait_stop=wait_stop)

        with patch.object(ChromeBrowser, "navigate_to", navigate):
            self.browser_js(
                f"/odoo/action-{action_id}/new",
                f"""(() => {{
                    const input = document.querySelector('[name="partner_latitude"] input');
                    if (input.value !== "1h 45m") {{
                        throw new Error(`Expected 1h 45m, got ${{input.value}}`);
                    }}
                    const usingNative = Intl.DurationFormat === window.nativeDurationFormat;
                    if (usingNative !== {json.dumps(has_native_formatter)}) {{
                        throw new Error("Unexpected duration formatter on the staff form");
                    }}
                    console.log({json.dumps(DEFAULT_SUCCESS_SIGNAL)});
                }})()""",
                ready="""Boolean(document.querySelector('[name="partner_latitude"] input')?.value)""",
                login=login,
            )
