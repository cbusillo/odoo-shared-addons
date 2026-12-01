from odoo.tests import HttpCase, tagged
from odoo.tests.common import new_test_user


@tagged("-at_install", "post_install")
class TestColorScheme(HttpCase):
    def test_staff_appearance_selects_the_backend_stylesheet(self) -> None:
        staff = new_test_user(self.env, login="house-appearance-staff", groups="base.group_user")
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
                response = self.url_open("/odoo", headers={"Sec-CH-Prefers-Color-Scheme": browser_scheme})
                response.raise_for_status()
                self.assertRegex(
                    response.text, rf'href="[^"]*/web\.assets_web{"_dark" if expected_scheme == "dark" else ""}\.min\.css"'
                )
