import json
from unittest.mock import patch

from odoo.tests import HttpCase, common, tagged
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
        duration = 1.75
        action = self.env["ir.actions.act_window"].create(
            {
                "name": "Synthetic duration form",
                "res_model": "res.partner",
                "view_mode": "form",
                "view_id": view.id,
                "context": repr({"default_partner_latitude": duration}),
            }
        )
        for has_native_formatter in (False, True):
            with self.subTest(has_native_formatter=has_native_formatter):
                self._check_duration_form(action.id, staff.login, duration, has_native_formatter)

    def _check_duration_form(self, action_id: int, login: str, duration: float, has_native_formatter: bool) -> None:
        init_script = "window.nativeDurationFormat = Intl.DurationFormat;"
        if not has_native_formatter:
            init_script += "delete Intl.DurationFormat;"

        class DurationFormatBrowser(ChromeBrowser):
            def navigate_to(self, url: str, wait_stop: bool = False) -> None:
                self._websocket_request(
                    "Page.addScriptToEvaluateOnNewDocument",
                    params={"source": init_script},
                )
                super().navigate_to(url, wait_stop=wait_stop)

        with patch.object(common, "ChromeBrowser", DurationFormatBrowser):
            self.browser_js(
                f"/odoo/action-{action_id}/new",
                f"""(() => {{
                    if (typeof window.nativeDurationFormat !== "function") {{
                        throw new Error("This regression test needs a browser with native Intl.DurationFormat");
                    }}
                    const input = document.querySelector('[name="partner_latitude"] input');
                    const formatter = Intl.DurationFormat;
                    const usingNative = formatter === window.nativeDurationFormat;
                    if (usingNative !== {json.dumps(has_native_formatter)}) {{
                        throw new Error("Unexpected duration formatter on the staff form");
                    }}
                    const {{ formatFloatTime }} = odoo.loader.modules.get("@web/views/fields/formatters");
                    let expected;
                    try {{
                        Intl.DurationFormat = window.nativeDurationFormat;
                        expected = formatFloatTime({duration});
                    }} finally {{
                        Intl.DurationFormat = formatter;
                    }}
                    if (input.value !== expected) {{
                        throw new Error(`Expected ${{expected}}, got ${{input.value}}`);
                    }}
                    const {{ parseFloatTime }} = odoo.loader.modules.get("@web/views/fields/parsers");
                    if (parseFloatTime(input.value, "hours") !== {duration}) {{
                        throw new Error("The displayed duration cannot be entered again");
                    }}
                    console.log({json.dumps(DEFAULT_SUCCESS_SIGNAL)});
                }})()""",
                ready="""Boolean(document.querySelector('[name="partner_latitude"] input')?.value)""",
                login=login,
            )
