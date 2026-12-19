from odoo.tests import TransactionCase


class TestExternalIdsMenu(TransactionCase):
    def test_external_ids_is_under_technical_settings(self) -> None:
        menu = self.env.ref("external_ids.menu_external_ids_root")

        self.assertEqual(menu.parent_id, self.env.ref("base.menu_custom"))
