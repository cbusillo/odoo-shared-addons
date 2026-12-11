from unittest.mock import patch

from odoo.addons.authentik_sso import post_init_hook
from odoo.addons.authentik_sso.models.authentik_config import (
    AUTHENTIK_ADMIN_GROUP_PARAM,
)
from odoo.tools import convert_file

from ..common_imports import common
from ..fixtures.base import UnitTestCase


@common.tagged(*common.UNIT_TAGS)
class TestAuthentikSso(UnitTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ConfigParameter = self.env["ir.config_parameter"].sudo()

    def test_normalize_authentik_validation_defaults(self) -> None:
        payload = {"sub": "user-1", "email": "user@example.com"}

        normalized = self.Users._normalize_authentik_validation(payload)

        self.assertEqual(normalized.get("user_id"), "user-1")
        self.assertEqual(normalized.get("login"), "user@example.com")
        self.assertEqual(normalized.get("email"), "user@example.com")
        self.assertEqual(normalized.get("name"), "user@example.com")

    def test_normalize_authentik_validation_empty_claim_overrides(self) -> None:
        payload = {"sub": "user-2", "email": "user2@example.com"}

        self.ConfigParameter.set_str("authentik_sso.user_id_claims", " ")
        self.ConfigParameter.set_str("authentik_sso.login_claims", " ")
        normalized = self.Users._normalize_authentik_validation(payload)

        self.assertEqual(normalized.get("user_id"), "user-2")
        self.assertEqual(normalized.get("login"), "user2@example.com")
        self.assertEqual(normalized.get("email"), "user2@example.com")

    def test_extract_authentik_groups(self) -> None:
        payload = {"roles": ["Admins", " Users ", ""]}

        self.ConfigParameter.set_str("authentik_sso.group_claim", "roles")
        groups = self.Users._extract_authentik_groups(payload)

        self.assertEqual(groups, {"Admins", "Users"})

    def test_apply_from_values_stores_runtime_settings(self) -> None:
        self.env["authentik.sso.config"].apply_from_values(
            {
                "admin_group": "Odoo Admins",
                "group_claim": "roles",
                "login_claims": "preferred_username,email",
                "name_claims": "display_name,email",
                "provider_name": "Internal SSO",
                "user_id_claims": "sub,email",
            }
        )

        self.assertEqual(self.ConfigParameter.get_str("authentik_sso.admin_group"), "Odoo Admins")
        self.assertEqual(self.ConfigParameter.get_str("authentik_sso.group_claim"), "roles")
        self.assertEqual(
            self.ConfigParameter.get_str("authentik_sso.login_claims"),
            "preferred_username,email",
        )
        self.assertEqual(
            self.ConfigParameter.get_str("authentik_sso.name_claims"),
            "display_name,email",
        )
        self.assertEqual(
            self.ConfigParameter.get_str("authentik_sso.provider_name"),
            "Internal SSO",
        )
        self.assertEqual(self.ConfigParameter.get_str("authentik_sso.user_id_claims"), "sub,email")

    def test_apply_from_values_creates_provider(self) -> None:
        self.env["authentik.sso.config"].apply_from_values(
            {
                "base_url": "https://auth.example.com/",
                "client_id": "client-123",
                "login_label": "Login with Authentik",
            }
        )

        provider = self.env["auth.oauth.provider"].search([("name", "=", "Authentik")], limit=1)
        self.assertTrue(provider)
        self.assertEqual(provider.client_id, "client-123")
        self.assertEqual(provider.auth_endpoint, "https://auth.example.com/application/o/authorize/")
        self.assertEqual(
            provider.validation_endpoint,
            "https://auth.example.com/application/o/userinfo/",
        )
        self.assertTrue(provider.enabled)

    def test_sync_authentik_groups_applies_mapping(self) -> None:
        provider = self.env["auth.oauth.provider"].create(
            {
                "name": "Authentik",
                "auth_endpoint": "https://auth.example.com/authorize",
                "validation_endpoint": "https://auth.example.com/userinfo",
                "body": "Login with Authentik",
                "enabled": True,
            }
        )
        engineering_group = self.env["res.groups"].create({"name": "Engineering"})
        mapping = self.AuthentikMapping.create(
            {
                "authentik_group": "Engineering",
                "odoo_groups": [(6, 0, [engineering_group.id])],
                "sequence": 5,
            }
        )
        self.assertTrue(mapping)

        self.env["ir.model.data"].create(
            {
                "name": "engineering_group",
                "module": "authentik_sso",
                "model": "res.groups",
                "res_id": engineering_group.id,
                "noupdate": True,
            }
        )
        user = self.env["res.users"].create(
            {
                "name": "OAuth User",
                "login": "oauth_user",
            }
        )

        self.Users._sync_authentik_groups(user, {"groups": ["Engineering"]}, provider.id)

        self.assertIn(user, engineering_group.user_ids)
        self.assertTrue(user.has_group("base.group_user"))

    def test_sync_authentik_groups_uses_fallback_mapping(self) -> None:
        provider = self.env["auth.oauth.provider"].create(
            {
                "name": "Authentik",
                "auth_endpoint": "https://auth.example.com/authorize",
                "validation_endpoint": "https://auth.example.com/userinfo",
                "body": "Login with Authentik",
                "enabled": True,
            }
        )
        fallback_group = self.env["res.groups"].create({"name": "Fallback Team"})
        fallback_mapping = self.AuthentikMapping.search([("is_fallback", "=", True)], limit=1)
        if not fallback_mapping:
            fallback_mapping = self.AuthentikMapping.create({"is_fallback": True})
        fallback_mapping.write({"odoo_groups": [(4, fallback_group.id)]})
        user = self.env["res.users"].create(
            {
                "name": "Fallback User",
                "login": "fallback_user",
            }
        )

        self.Users._sync_authentik_groups(user, {}, provider.id)

        self.assertIn(user, fallback_group.user_ids)

    def test_sync_authentik_groups_without_mapping_logs_warning(self) -> None:
        provider = self.env["auth.oauth.provider"].create(
            {
                "name": "Authentik",
                "auth_endpoint": "https://auth.example.com/authorize",
                "validation_endpoint": "https://auth.example.com/userinfo",
                "body": "Login with Authentik",
                "enabled": True,
            }
        )
        self.AuthentikMapping.search([]).unlink()
        user = self.env["res.users"].create(
            {
                "name": "No Mapping User",
                "login": "no_mapping_user",
            }
        )

        existing_groups = user.group_ids
        with self.assertLogs("odoo.addons.authentik_sso.models.res_users", level="WARNING"):
            self.Users._sync_authentik_groups(user, {"groups": ["Engineering"]}, provider.id)

        self.assertEqual(user.group_ids, existing_groups)

    def test_template_upgrade_keeps_user_and_only_real_login_change_sends_mail(self) -> None:
        template = self.env.ref("authentik_sso.authentik_template_user")
        xml_id = (
            self.env["ir.model.data"].sudo().search([("module", "=", "authentik_sso"), ("name", "=", "authentik_template_user")])
        )
        xml_id.write({"noupdate": False})
        mail = self.env["mail.mail"].sudo()
        with patch.object(type(mail), "send", autospec=True):
            before = mail.search([])
            template.write({"login": "fixture-template-login"})
            login_notice = mail.search([]) - before
            self.assertEqual(len(login_notice), 1)
            convert_file(self.env(su=True), "authentik_sso", "data/authentik_template_user.xml", {})
            self.assertEqual(set(mail.search([]).ids), set((before | login_notice).ids))
        self.assertEqual(template.login, "fixture-template-login")

    def _load_mapping_data(self, mode: str) -> None:
        # Load the shipped mapping data the way Odoo's module loader does.
        convert_file(
            self.env(su=True),
            "authentik_sso",
            "data/authentik_group_mapping_data.xml",
            {},
            mode,
        )

    def test_module_upgrade_keeps_edited_default_mappings(self) -> None:
        admin_mapping = self.env.ref("authentik_sso.authentik_group_mapping_admins")
        fallback_mapping = self.env.ref("authentik_sso.authentik_group_mapping_fallback")
        admin_custom_group = self.env["res.groups"].create({"name": "Custom Admin"})
        fallback_custom_group = self.env["res.groups"].create({"name": "Custom Fallback"})
        admin_mapping.write({"odoo_groups": [(6, 0, [admin_custom_group.id])]})
        fallback_mapping.write({"odoo_groups": [(6, 0, [fallback_custom_group.id])]})
        # Databases installed before the data became noupdate store the
        # records as updatable; only the data file can protect them.
        self.env["ir.model.data"].sudo().search(
            [
                ("module", "=", "authentik_sso"),
                ("model", "=", "authentik.sso.group.mapping"),
            ]
        ).write({"noupdate": False})

        self._load_mapping_data("update")

        self.assertEqual(admin_mapping.odoo_groups, admin_custom_group)
        self.assertEqual(fallback_mapping.odoo_groups, fallback_custom_group)

    def test_settings_apply_keeps_existing_admin_mapping(self) -> None:
        admin_user = self.env.ref("base.user_admin")
        system_group = self.env.ref("base.group_system")
        mapping = self.env.ref("authentik_sso.authentik_group_mapping_admins")
        extra_group = self.env["res.groups"].create({"name": "Extra Admin"})
        admin_user.write({"group_ids": [(4, extra_group.id)]})
        self.ConfigParameter.set_str(AUTHENTIK_ADMIN_GROUP_PARAM, False)

        # A mapping holding only the system group is a choice, not a
        # placeholder to refill from the admin user's groups.
        mapping.write({"odoo_groups": [(6, 0, [system_group.id])]})
        self.AuthentikMapping.ensure_default_mappings()
        self.assertEqual(mapping.odoo_groups, system_group)

        custom_group = self.env["res.groups"].create({"name": "Custom Admin"})
        mapping.write({"odoo_groups": [(6, 0, [system_group.id, custom_group.id])]})
        self.AuthentikMapping.ensure_default_mappings()
        self.assertEqual(mapping.odoo_groups, system_group | custom_group)

    def test_settings_apply_keeps_disabled_default_mappings_disabled(self) -> None:
        self.ConfigParameter.set_str(AUTHENTIK_ADMIN_GROUP_PARAM, False)
        defaults = self.env.ref("authentik_sso.authentik_group_mapping_admins") | self.AuthentikMapping.search(
            [("is_fallback", "=", True)]
        )
        defaults.write({"active": False})
        mappings_before = self.AuthentikMapping.with_context(active_test=False).search([])

        self.AuthentikMapping.ensure_default_mappings()

        self.assertEqual(self.AuthentikMapping.with_context(active_test=False).search([]), mappings_before)
        self.assertFalse(defaults.filtered("active"))

        admin_mapping = self.env.ref("authentik_sso.authentik_group_mapping_admins")
        groups_before = admin_mapping.odoo_groups
        self.AuthentikMapping.ensure_default_mappings(seed_admin_mapping=True)
        self.assertEqual(admin_mapping.odoo_groups, groups_before)
        self.assertEqual(self.AuthentikMapping.with_context(active_test=False).search([]), mappings_before)

    def test_new_install_seeds_admin_mapping_from_admin_user(self) -> None:
        admin_user = self.env.ref("base.user_admin")
        extra_group = self.env["res.groups"].create({"name": "Extra Admin"})
        admin_user.write({"group_ids": [(4, extra_group.id)]})
        # Use the default Authentik admin group name, as a new install does.
        self.ConfigParameter.set_str(AUTHENTIK_ADMIN_GROUP_PARAM, False)
        self.AuthentikMapping.search([]).unlink()

        self._load_mapping_data("init")
        with patch.object(self.env.cr, "commit"):
            post_init_hook(self.env(su=True))

        mapping = self.env.ref("authentik_sso.authentik_group_mapping_admins")
        self.assertEqual(set(mapping.odoo_groups.ids), set(admin_user.group_ids.ids))
        self.assertIn(extra_group, mapping.odoo_groups)
