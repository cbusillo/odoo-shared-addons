from odoo.addons.ebay_connector_core.services.ebay_ids import EBAY_SYSTEM_CODE
from odoo.tests import TransactionCase


class TestEbaySystemInstall(TransactionCase):
    def test_install_seeds_system_without_owning_the_row(self) -> None:
        system = self.env["external.system"].with_context(active_test=False).search([("code", "=", EBAY_SYSTEM_CODE)])
        self.assertEqual(len(system), 1)
        self.assertFalse(system.get_external_id()[system.id])

    def test_seed_reuses_existing_system_and_preserves_its_url(self) -> None:
        systems = self.env["external.system"].with_context(active_test=False)
        existing = systems.search([("code", "=", EBAY_SYSTEM_CODE)])
        existing.write({"url": "https://www.ebay.com/custom", "active": False})

        systems._ensure_ebay_connector_system()

        self.assertEqual(systems.search([("code", "=", EBAY_SYSTEM_CODE)]), existing)
        self.assertEqual(existing.url, "https://www.ebay.com/custom")
        self.assertFalse(existing.active)
