import re

from odoo.tests import HttpCase, tagged
from odoo.tests.common import new_test_user


@tagged("-at_install", "post_install")
class TestColorScheme(HttpCase):
    def test_staff_appearance_selects_the_backend_stylesheet(self) -> None:
        staff = new_test_user(self.env, login="house-appearance-staff")
        preferences = staff.with_user(staff)
        self.assertEqual(preferences.backend_color_scheme, "light")
        self.authenticate(staff.login, staff.login)

        for preference, browser_scheme, expected_scheme in (
            ("dark", "light", "dark"),
            ("light", "dark", "light"),
            ("device", "dark", "dark"),
            ("device", "light", "light"),
        ):
            with self.subTest(preference=preference, browser_scheme=browser_scheme):
                preferences.write({"backend_color_scheme": preference})
                preferences.invalidate_recordset(["backend_color_scheme"])
                self.assertEqual(preferences.backend_color_scheme, preference)
                self._assert_backend_scheme(expected_scheme, {"Sec-CH-Prefers-Color-Scheme": browser_scheme})

        self.opener.cookies.set("color_scheme", "dark", domain="127.0.0.1", path="/")
        self._assert_backend_scheme("dark")

    def _assert_backend_scheme(self, expected_scheme: str, headers: dict[str, str] | None = None) -> None:
        response = self.url_open("/odoo", headers=headers)
        response.raise_for_status()
        bundle = "web.assets_web_dark" if expected_scheme == "dark" else "web.assets_web"
        stylesheets = re.findall(rf'href="([^"]*/{re.escape(bundle)}\.min\.css)"', response.text)
        self.assertTrue(stylesheets, f"The backend did not select {bundle}")
        if expected_scheme == "dark":
            css = self.url_open(stylesheets[0])
            css.raise_for_status()
            self.assertIn(".o_house_app_grid", css.text)
