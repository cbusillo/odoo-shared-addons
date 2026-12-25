from typing import LiteralString, cast

from odoo.addons.authentik_sso.tests.fixtures.base import UnitTestCase
from odoo.modules.neutralize import get_neutralization_queries


class TestAuthentikNeutralize(UnitTestCase):
    def test_neutralize_clears_session_and_preserves_user(self) -> None:
        user = self.Users.sudo().create(
            {
                "name": "Fixture Staff",
                "login": "fixture-staff@example.test",
                "authentik_session_key": "copied-session",
            }
        )
        self.env.flush_all()
        for _ in range(2):
            for query in get_neutralization_queries(["authentik_sso"]):
                self.env.cr.execute(cast(LiteralString, query))
            self.env.invalidate_all(flush=False)
            self.assertTrue(user.exists())
            self.assertEqual(user.login, "fixture-staff@example.test")
            self.assertFalse(user.authentik_session_key)
