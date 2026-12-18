from odoo.addons.web.tests.test_js import HootCommon, unit_test_error_checker
from odoo.tests import tagged

SUITE = "@house_standard/offline_new_lines"


@tagged("-at_install", "post_install")
class TestOfflineNewLines(HootCommon):
    def test_new_record_with_lines_keeps_them_after_a_lost_save(self) -> None:
        self.browser_js(
            f"/web/tests?headless&loglevel=2&preset=desktop&timeout=15000&id={self._generate_hash(SUITE)}",
            "",
            "",
            login="admin",
            timeout=600,
            success_signal="[HOOT] Test suite succeeded",
            error_checker=unit_test_error_checker,
        )
