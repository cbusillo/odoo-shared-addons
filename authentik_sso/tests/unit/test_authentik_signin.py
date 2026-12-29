import json
import time
from base64 import urlsafe_b64encode
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from odoo import SUPERUSER_ID, Command, api
from odoo.addons.bus.session_helpers import check_sessions
from odoo.exceptions import AccessDenied
from odoo.http.session import get_default_session, session_store
from odoo.tools import mute_logger

from ...models import res_users as res_users_module
from ...models.authentik_config import (
    AUTHENTIK_CALLBACK_MODE_PARAM,
    AUTHENTIK_CALLBACK_MODES,
    AUTHENTIK_NONCE_SESSION_KEY,
    EXISTING_USER_MODE,
    PROVISION_MODE,
    PROVISION_ONCE_MODE,
)
from ..common_imports import common
from ..fixtures.base import UnitTestCase
from ..fixtures.id_tokens import AuthentikSigner, application_claims

AUTHENTIK_APPLICATIONS = "https://auth.example.test/application/o/"
SITE_ISSUER = f"{AUTHENTIK_APPLICATIONS}this-site/"
SITE_CLIENT_ID = "this-site-client"
OTHER_ISSUER = f"{AUTHENTIK_APPLICATIONS}another-app/"


@common.tagged(*common.UNIT_TAGS)
class TestAuthentikSignin(UnitTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.site_signer = AuthentikSigner("this-site-key")
        cls.other_signer = AuthentikSigner("other-key")

    def setUp(self) -> None:
        super().setUp()
        self.key_addresses_read: list[str] = []
        provider_model = self.env["auth.oauth.provider"]
        self.provider = provider_model.search([("name", "=", "Authentik")], limit=1) or provider_model.create(
            {
                "name": "Authentik",
                "auth_endpoint": "https://auth.example.test/authorize",
                "validation_endpoint": "https://auth.example.test/userinfo",
                "body": "Login with Authentik",
                "enabled": True,
            }
        )
        self.engineering_group = self.env["res.groups"].create({"name": "Signin Engineering"})
        self.AuthentikMapping.create(
            {
                "authentik_group": "Engineering",
                "odoo_groups": [(6, 0, [self.engineering_group.id])],
                "sequence": 5,
            }
        )
        self.portal_group = self.env["res.groups"].create(
            {"name": "Client Portal", "implied_ids": [Command.link(self.env.ref("base.group_portal").id)]}
        )
        self.AuthentikMapping.create({"authentik_group": "Clients", "odoo_groups": [Command.link(self.portal_group.id)]})
        self.provider.write({"client_id": SITE_CLIENT_ID, "auth_endpoint": f"{AUTHENTIK_APPLICATIONS}authorize/"})
        # Uninvited signup stays closed; Authentik users must still be created.
        self.env["ir.config_parameter"].sudo().set_str("auth_signup.invitation_scope", "b2b")

    def _signin(
        self, validation: dict[str, object], *, access_token: str = "token-1", token: str | None = None, signup_tz: str | None = None
    ) -> str | None:
        params = {"access_token": access_token, "state": json.dumps({"t": token})}
        self.env.flush_all()
        context: dict[str, int | str] = {"host_id": self.env.ref("base.default_website").id}
        if signup_tz:
            context["signup_tz"] = signup_tz
        anonymous_env = api.Environment(self.env.cr, None, context)
        with patch.object(self.env.cr.transaction, "default_env", anonymous_env):
            login = anonymous_env["res.users"].with_user(SUPERUSER_ID)._auth_oauth_signin(self.provider.id, validation, params)
            anonymous_env.cr.flush()
            return login

    def test_existing_user_signs_in_and_gets_mapped_groups(self) -> None:
        user = self.Users.create(
            {
                "name": "Existing Staff",
                "login": "existing.staff@example.test",
                "oauth_provider_id": self.provider.id,
                "oauth_uid": "sub-existing",
                "tz": "Asia/Tokyo",
            }
        )

        login = self._signin(
            {"sub": "sub-existing", "email": "existing.staff@example.test", "groups": ["Engineering"]},
            access_token="token-existing",
            signup_tz="Europe/Rome",
        )

        self.assertEqual(login, user.login)
        self.assertEqual(user.sudo().oauth_access_token, "token-existing")
        self.assertIn(user, self.engineering_group.user_ids)
        self.assertEqual(user.tz, "Asia/Tokyo")

    def test_new_staff_timezone_prefers_browser_then_template_then_company(self) -> None:
        template = self.env.ref("authentik_sso.authentik_template_user")
        template.company_id.tz = "Pacific/Auckland"

        for subject, browser_tz, template_tz in (
            ("browser", "Asia/Tokyo", "Europe/Rome"),
            ("template", None, "Europe/Rome"),
            ("company", None, False),
        ):
            with self.subTest(source=subject):
                template.tz = template_tz
                login = self._signin({"sub": subject, "email": f"{subject}@example.test"}, signup_tz=browser_tz)
                user = self.Users.search([("login", "=", login)])
                self.assertEqual(user.tz, browser_tz or template_tz or template.company_id.tz)

    def test_new_staff_uses_odoo_default_if_company_timezone_was_cleared(self) -> None:
        template = self.env.ref("authentik_sso.authentik_template_user")
        template.tz = False
        template.company_id.tz = False

        login = self._signin({"sub": "no-configured-tz", "email": "no-configured-tz@example.test"})
        user = self.Users.search([("login", "=", login)])

        self.assertTrue(user.tz)
        self.assertFalse(template.company_id.tz)

    def test_invited_staff_keeps_their_contacts_timezone_without_a_cookie(self) -> None:
        address = "invited-staff@example.test"
        partner = self.env["res.partner"].create({"name": "Invited Staff", "email": address, "tz": "Asia/Tokyo"})
        self.env.ref("authentik_sso.authentik_template_user").tz = "Europe/Rome"
        partner.signup_prepare()

        login = self._signin({"sub": "invited-staff", "email": address}, token=partner._generate_signup_token())
        user = self.Users.search([("login", "=", login)])

        self.assertEqual(user.partner_id, partner)
        self.assertEqual(user.tz, "Asia/Tokyo")

    def test_repeat_signin_keeps_the_first_session_without_keeping_the_old_oauth_credential(self) -> None:
        claims = {"sub": "second-device", "email": "second-device@example.test", "groups": ["Engineering"]}
        login = self._signin(claims)
        user = self.Users.search([("login", "=", login)])
        first_session = user._compute_session_token("first-browser")

        self.assertEqual(self._signin(claims, access_token="token-2"), login)

        self.assertEqual(user._compute_session_token("first-browser"), first_session)
        credential = {"type": "oauth_token", "login": user.login, "token": "token-1"}
        with self.assertRaises(AccessDenied):
            self.Users.authenticate(credential, {"interactive": True})
        auth_info = self.Users.authenticate({**credential, "token": "token-2"}, {"interactive": True})
        self.assertEqual(auth_info["uid"], user.id)

    def test_live_updates_accept_the_session_after_each_signin(self) -> None:
        claims = {"sub": "live-updates", "email": "live-updates@example.test"}
        login = self._signin(claims)
        user = self.Users.search([("login", "=", login)])
        store = session_store()
        session = store.new()
        session.update(get_default_session(), db=self.env.cr.dbname, uid=user.id, login=login)
        session["session_token"] = user._compute_session_token(session.sid)
        store.save(session)
        self.addCleanup(store.delete, session)

        self.assertIn(session.sid, check_sessions(self.env.cr, [session]))
        self.assertEqual(self._signin(claims, access_token="token-2"), login)
        self.assertIn(session.sid, check_sessions(self.env.cr, [session]))

        user.with_user(user).remove_oauth_access_token()
        self.env.flush_all()
        self.assertNotIn(session.sid, check_sessions(self.env.cr, [session]))

    def test_clearing_oauth_token_keeps_old_sessions_revoked_after_signin(self) -> None:
        claims = {"sub": "revoked", "email": "revoked@example.test"}
        login = self._signin(claims)
        user = self.Users.search([("login", "=", login)])
        session_token = user._compute_session_token("revoked-browser")

        user.with_user(user).remove_oauth_access_token()
        self.env.flush_all()
        self.assertNotEqual(user._compute_session_token("revoked-browser"), session_token)

        self.assertEqual(self._signin(claims, access_token="token-2"), login)
        self.assertNotEqual(user._compute_session_token("revoked-browser"), session_token)

    def test_authentik_group_changes_keep_old_sessions_revoked_after_access_is_restored(self) -> None:
        claims = {"sub": "changed-access", "email": "changed-access@example.test", "groups": ["Engineering"]}
        login = self._signin(claims)
        user = self.Users.search([("login", "=", login)])
        first_session = user._compute_session_token("first-browser")

        self.assertEqual(self._signin({**claims, "groups": []}, access_token="token-2"), login)
        self.assertNotIn(user, self.engineering_group.user_ids)
        self.assertNotEqual(user._compute_session_token("first-browser"), first_session)

        self.assertEqual(self._signin(claims, access_token="token-3"), login)
        self.assertIn(user, self.engineering_group.user_ids)
        self.assertNotEqual(user._compute_session_token("first-browser"), first_session)

    def test_anonymous_transaction_creates_internal_oauth_user(self) -> None:
        login = self._signin({"sub": "sub-new", "email": "new.staff@example.test", "name": "New Staff", "groups": ["Engineering"]})

        user = self.Users.search([("login", "=", login)])
        self.assertEqual(login, "new.staff@example.test")
        self.assertEqual(user.oauth_uid, "sub-new")
        self.assertEqual(user.oauth_provider_id, self.provider)
        self.assertEqual(user.name, "New Staff")
        self.assertTrue(user.active)
        self.assertFalse(user.share)
        self.assertTrue(user.has_group("base.group_user"))
        self.assertIn(user, self.engineering_group.user_ids)

    def test_provision_once_grants_mapped_groups_only_at_account_creation(self) -> None:
        self.env["authentik.sso.config"].apply_from_values(
            {"callback_mode": PROVISION_ONCE_MODE, "base_url": "https://auth.example.test", "client_id": SITE_CLIENT_ID}
        )
        address = "provision-once@example.test"
        claims: dict[str, object] = {"sub": "provision-once", "email": address, "groups": ["Engineering"]}
        self.assertEqual(self._signin(claims, signup_tz="Asia/Tokyo"), address)
        user = self.Users.search([("login", "=", address)])
        self.assertEqual((user.oauth_provider_id, user.oauth_uid, user.tz), (self.provider, claims["sub"], "Asia/Tokyo"))
        self.assertIn(self.engineering_group, user.group_ids)

        local_group = self.env["res.groups"].create({"name": "Locally Assigned"})
        self.AuthentikMapping.create({"authentik_group": "Local Choice", "odoo_groups": [Command.link(local_group.id)]})
        user.write({"group_ids": [Command.unlink(self.engineering_group.id), Command.link(local_group.id)]})
        groups = (user.group_ids, user.all_group_ids)
        session = user._compute_session_token("first-browser")

        self.assertEqual(self._signin(claims), address)
        self.assertEqual((user.group_ids, user.all_group_ids), groups)
        refreshed_credential = "returning-staff"
        self.assertEqual(self._signin({**claims, "groups": []}, access_token=refreshed_credential), address)
        self.assertEqual((user.group_ids, user.all_group_ids), groups)
        self.assertEqual(user.sudo().oauth_access_token, refreshed_credential)
        self.assertEqual(user._compute_session_token("first-browser"), session)

    def test_provision_once_never_replaces_groups_after_exclusive_signup(self) -> None:
        mapping = self._exclusive_mapping()
        address = "exclusive-once@example.test"
        claims: dict[str, object] = {"sub": "exclusive-once", "email": address, "groups": ["Restricted"]}

        with patch.object(type(self.Users), "_authentik_callback_mode", PROVISION_ONCE_MODE):
            self.assertEqual(self._signin(claims), address)
            user = self.Users.search([("login", "=", address)])
            self._assert_exclusive_backend(user, mapping)
            user.write({"group_ids": [Command.link(self.engineering_group.id)]})
            groups = (user.group_ids, user.all_group_ids)
            for provider_groups in (["Restricted"], ["Engineering"], []):
                with self.subTest(provider_groups=provider_groups):
                    self.assertEqual(self._signin({**claims, "groups": provider_groups}), address)
                    self.assertEqual((user.group_ids, user.all_group_ids), groups)

    def test_provision_once_preserves_locally_set_portal_groups(self) -> None:
        address = "portal-once@example.test"
        claims: dict[str, object] = {"sub": "portal-once", "email": address, "groups": ["Clients"]}
        with patch.object(type(self.Users), "_authentik_callback_mode", PROVISION_ONCE_MODE):
            self.assertEqual(self._signin(claims), address)
            portal = self.Users.search([("login", "=", address)])
            self.assertEqual(portal.group_ids, self.portal_group)
            portal.group_ids = self.env.ref("base.group_portal")
            groups = portal.group_ids
            self.assertEqual(self._signin(claims), address)
            self.assertEqual(portal.group_ids, groups)

    def test_provision_once_refuses_reset_tokens_for_existing_accounts(self) -> None:
        user = self.Users.create({"name": "Local Staff", "login": "reset-once@example.test"})
        user.partner_id.signup_prepare("reset")
        claims: dict[str, object] = {"sub": "reset-once", "email": user.login, "groups": ["Engineering"]}
        with patch.object(type(self.Users), "_authentik_callback_mode", PROVISION_ONCE_MODE):
            self._assert_callback_refused(claims, user.partner_id._generate_signup_token())
        self.assertEqual(user.partner_id.signup_type, "reset")

    def _exclusive_mapping(self) -> "odoo.model.authentik_sso_group_mapping":
        group = self.env["res.groups"].create({"name": "Restricted Backend"})
        module, name = "authentik_sso", "fixture_restricted_backend"
        self.env["ir.model.data"].create({"module": module, "name": name, "model": group._name, "res_id": group.id})
        light_groups = (*group._get_light_group_xmlids(), f"{module}.{name}")
        self.enterContext(patch.object(type(group), "_get_light_group_xmlids", return_value=light_groups))
        group._apply_group_regular()
        return self.AuthentikMapping.create(
            {"authentik_group": "Restricted", "odoo_groups": [Command.link(group.id)], "exclusive_internal": True}
        )

    def _assert_exclusive_backend(self, user: "odoo.model.res_users", mapping: "odoo.model.authentik_sso_group_mapping") -> None:
        direct_groups = mapping.odoo_groups | self.env.ref("base.group_user")
        self.assertEqual(user.group_ids, direct_groups)
        self.assertEqual(user.all_group_ids, direct_groups.all_implied_ids)
        self.assertNotIn(self.env.ref("base.group_user_regular"), user.all_group_ids)
        self.assertFalse(user.share)

    def test_exclusive_backend_ignores_template_groups_and_home_action_and_other_mappings(self) -> None:
        mapping = self._exclusive_mapping()
        template = self.env.ref("authentik_sso.authentik_template_user")
        admin_action = self.env.ref("authentik_sso.action_authentik_group_mapping")
        template.write({"group_ids": [Command.link(self.env.ref("base.group_partner_manager").id)], "action_id": admin_action.id})
        default_action = self.env["ir.actions.act_window"].create({"name": "Default Home", "res_model": "res.partner"})
        self.env["ir.default"].set("res.users", "action_id", default_action.id)
        admins = self.env.ref("authentik_sso.authentik_group_mapping_admins")
        address = "restricted@example.test"
        claims = {"uid": "restricted-subject", "preferred_username": address, "groups": ["RESTRICTED", admins.authentik_group]}
        self.assertEqual(self._signin(claims), address)
        user = self.Users.search([("login", "=", address)])
        self._assert_exclusive_backend(user, mapping)
        self.assertEqual(user.action_id.id, default_action.id)

        user.group_ids = [Command.link(self.engineering_group.id)]
        user.action_id = False
        self.assertEqual(self._signin(claims, access_token="repeat"), address)
        self.assertEqual(user.sudo().oauth_access_token, "repeat")
        self._assert_exclusive_backend(user, mapping)
        self.assertFalse(user.action_id)

    def test_exclusive_backend_and_staff_transitions_in_both_callback_modes(self) -> None:
        mapping = self._exclusive_mapping()
        staff_groups = self.engineering_group | self.env.ref("base.group_user")
        staff_home = self.env.ref("authentik_sso.action_authentik_group_mapping")
        self.env.ref("authentik_sso.authentik_template_user").action_id = staff_home.id
        default_home = self.Users.default_get(["action_id"]).get("action_id", False)
        for mode in (PROVISION_MODE, EXISTING_USER_MODE):
            with self.subTest(mode=mode):
                address = f"{mode}@example.test"
                if mode == EXISTING_USER_MODE:
                    self._select_existing_users()
                    self.Users.create(
                        {
                            "name": "Local Staff",
                            "login": address,
                            "group_ids": [Command.set(staff_groups.ids)],
                            "action_id": staff_home.id,
                        }
                    )
                identity = {"sub": mode, "email": address, "email_verified": True}
                staff = {**identity, "groups": ["Engineering"]}
                restricted = {**identity, "groups": "Restricted"}
                first_claims = restricted if mode == EXISTING_USER_MODE else staff
                self.assertEqual(self._signin(first_claims), address)
                user = self.Users.search([("login", "=", address)])
                if mode == EXISTING_USER_MODE:
                    self._assert_exclusive_backend(user, mapping)
                    self.assertEqual(user.action_id.id, default_home)
                else:
                    self.assertEqual(user.group_ids, staff_groups)
                    self.assertEqual(user.action_id.id, staff_home.id)
                for claims in (restricted, staff, restricted):
                    self.assertEqual(self._signin(claims), address)
                    if claims is restricted:
                        self._assert_exclusive_backend(user, mapping)
                        self.assertEqual(user.action_id.id, default_home)
                    else:
                        self.assertEqual(user.group_ids, staff_groups)
                        user.action_id = staff_home.id
                self.assertEqual(self.Users.search([("oauth_uid", "=", mode), ("oauth_provider_id", "=", self.provider.id)]), user)

    def test_missing_or_partial_exclusive_mapping_refuses_without_staff_fallback(self) -> None:
        mapping = self._exclusive_mapping()
        fallback = self.env.ref("authentik_sso.authentik_group_mapping_fallback")
        fallback.odoo_groups = [Command.link(self.engineering_group.id)]
        address = "restricted-fallback@example.test"
        claims = {"sub": "role-fallback", "email": address, "groups": ["Restricted"]}
        self.assertEqual(self._signin(claims), address)
        user = self.Users.search([("login", "=", address)])

        self._assert_callback_refused({"sub": claims["sub"]})
        mapping.active = False
        self._assert_callback_refused(claims)
        mapping.write({"active": True, "odoo_groups": [Command.clear()]})
        self._assert_callback_refused(claims)
        self._assert_callback_refused({**claims, "sub": "new-partial", "email": "partial@example.test"})
        self.assertTrue(user.sudo().authentik_exclusive_internal)
        self.assertNotIn(self.engineering_group, user.group_ids)

    def test_exclusive_mapping_refuses_regular_and_mixed_user_types(self) -> None:
        mapping = self._exclusive_mapping()
        claims = {"sub": "invalid-role", "email": "invalid-role@example.test", "groups": ["Restricted"]}
        self._assert_callback_refused({**claims, "groups": ["Restricted", "Clients"]})
        mapping.odoo_groups = [Command.set(self.engineering_group.ids)]
        self._assert_callback_refused(claims)

    def test_portal_mapping_provisions_and_signs_back_into_the_same_user(self) -> None:
        address = "client@example.test"
        claims = {"id": "client-subject", "preferred_username": address, "groups": ["CLIENTS", "Unmapped"]}
        staff_action = self.env["ir.actions.act_window"].create({"name": "Staff Home", "res_model": "res.partner"})
        staff_template = self.env.ref("authentik_sso.authentik_template_user")
        staff_template.write({"action_id": staff_action.id, "tz": "Europe/Rome"})
        staff_template.company_id.tz = "Pacific/Auckland"

        self.assertEqual(self._signin(claims), address)
        user = self.Users.search([("login", "=", address)])
        self.assertEqual((user.oauth_provider_id, user.oauth_uid), (self.provider, "client-subject"))
        self.assertEqual(user.action_id, self.env.ref("base.template_portal_user_id").action_id)
        self.assertFalse(user.tz)
        self.assertEqual(user.group_ids, self.portal_group)
        self.assertTrue(user.has_group("base.group_portal"))
        self.assertFalse(user.has_group("base.group_user"))

        self.assertEqual(self._signin(claims, access_token="repeat"), user.login)
        self.assertEqual(user.sudo().oauth_access_token, "repeat")
        self.assertEqual(user.group_ids, self.portal_group)
        self.assertFalse(user.has_group("base.group_user"))

    def test_missing_and_unmapped_claims_keep_staff_fallback(self) -> None:
        fallback_group = self.env["res.groups"].create({"name": "Staff Fallback"})
        self.AuthentikMapping.search([("is_fallback", "=", True)]).odoo_groups = [Command.link(fallback_group.id)]
        self.AuthentikMapping.create({"authentik_group": "Incomplete"})
        claims_by_subject = {"missing": {}, "unmapped": {"groups": ["Unmapped", "Incomplete"]}}
        for subject, claims in claims_by_subject.items():
            with self.subTest(subject=subject):
                login = self._signin({**claims, "sub": subject, "email": f"{subject}@example.test"})
                user = self.Users.search([("login", "=", login)])
                self.assertTrue(user.has_group("base.group_user"))
                self.assertFalse(user.has_group("base.group_portal"))
                self.assertEqual(fallback_group in user.group_ids, subject == "missing")

    def test_admin_mapping_stays_internal_and_mixed_user_types_are_refused(self) -> None:
        admin_mapping = self.env.ref("authentik_sso.authentik_group_mapping_admins")
        claims = {"sub": "new-admin", "email": "new-admin@example.test", "groups": [admin_mapping.authentik_group]}
        self._assert_callback_refused({**claims, "groups": [admin_mapping.authentik_group, "Clients"]})
        login = self._signin(claims)
        user = self.Users.search([("login", "=", login)])
        self.assertTrue(user.has_group("base.group_system"))
        self.assertTrue(user.has_group("base.group_user"))
        self.assertFalse(user.has_group("base.group_portal"))

    def test_shared_callback_refuses_portal_and_staff_role_changes(self) -> None:
        portal_claims = {"sub": "changing-client", "email": "changing-client@example.test", "groups": ["Clients"]}
        staff_claims = {"sub": "changing-staff", "email": "changing-staff@example.test", "groups": ["Engineering"]}
        self._signin(portal_claims)
        self._signin(staff_claims)

        settings = self.env["ir.config_parameter"].sudo()
        for mode in AUTHENTIK_CALLBACK_MODES:
            settings.set_str(AUTHENTIK_CALLBACK_MODE_PARAM, mode)
            with self.subTest(mode=mode):
                self._assert_callback_refused({**portal_claims, "groups": ["Engineering"]})
                self._assert_callback_refused({**portal_claims, "groups": []})
                self._assert_callback_refused({**staff_claims, "groups": ["Clients"]})
        settings.set_str(AUTHENTIK_CALLBACK_MODE_PARAM, PROVISION_MODE)
        self.AuthentikMapping.search([]).active = False
        self._assert_callback_refused(portal_claims)

    def test_portal_provisioning_refuses_invitation_and_reset_tokens(self) -> None:
        claims = {"sub": "invited-client", "email": "invited-client@example.test", "groups": ["Clients"]}
        partner = self.env["res.partner"].create({"name": "Invited Client", "email": claims["email"]})
        partner.signup_prepare()
        self._assert_callback_refused(claims, partner._generate_signup_token())
        self.assertEqual(partner.signup_type, "signup")
        self.assertFalse(partner.user_ids)

        login = self._signin(claims)
        user = self.Users.search([("login", "=", login)])
        user.partner_id.signup_prepare("reset")
        self._assert_callback_refused(claims, user.partner_id._generate_signup_token())
        self.assertEqual(user.partner_id.signup_type, "reset")

    @mute_logger("odoo.addons.authentik_sso.models.res_users")
    def test_portal_provisioning_refuses_an_existing_email_with_a_different_login(self) -> None:
        address = "local-client@example.test"
        self.Users.create(
            {"name": "Local Portal", "login": "local-client", "email": address, "group_ids": [Command.set(self.portal_group.ids)]}
        )
        self._assert_callback_refused({"sub": "new-client", "email": address, "groups": ["Clients"]})

    @mute_logger("odoo.addons.authentik_sso.models.res_users")
    def test_provisioning_rolls_back_a_refused_staff_link_to_a_portal_user(self) -> None:
        user = self.Users.create(
            {"name": "Local Portal", "login": "local-portal@example.test", "group_ids": [Command.set(self.portal_group.ids)]}
        )
        user.partner_id.signup_prepare("reset")
        claims = {"sub": "staff-subject", "email": "staff@example.test", "groups": ["Engineering"]}

        self._assert_callback_refused(claims, user.partner_id._generate_signup_token())
        self.assertEqual(user.partner_id.signup_type, "reset")

    @mute_logger("odoo.addons.authentik_sso.models.res_users")
    def test_missing_subject_is_denied(self) -> None:
        with self.assertRaises(AccessDenied):
            self._signin({"groups": ["Engineering"]})

    def test_unknown_user_without_creation_returns_nothing(self) -> None:
        login = (
            self.Users.sudo()
            .with_context(no_user_creation=True)
            ._auth_oauth_signin(
                self.provider.id,
                {"sub": "sub-unknown", "email": "unknown@example.test"},
                {"access_token": "token", "state": json.dumps({})},
            )
        )

        self.assertIsNone(login)
        self.assertFalse(self.Users.search([("login", "=", "unknown@example.test")]))

    @mute_logger("odoo.addons.authentik_sso.models.res_users", "odoo.sql_db")
    def test_existing_local_user_is_not_linked_by_email(self) -> None:
        local_user = self.Users.create({"name": "Local Staff", "login": "local.staff@example.test"})

        # Not assertRaises: Odoo's version rolls back a savepoint, which would
        # hide an aborted transaction or a link written before the refusal.
        try:
            self._signin({"sub": "sub-local", "email": "local.staff@example.test"})
        except AccessDenied:
            pass
        else:
            self.fail("Sign-in with a taken login was not refused.")

        self.env.invalidate_all()
        self.assertFalse(local_user.oauth_uid)
        self.assertEqual(self.Users.search_count([("login", "=", "local.staff@example.test")]), 1)

    def _other_provider_signin(self, subject: str) -> str | None:
        provider = self.env.ref("auth_oauth.provider_openerp")
        users = self.Users.with_user(SUPERUSER_ID).with_context(
            authentik_signup_user_type="internal", host_id=self.env.ref("base.default_website").id
        )
        return users._auth_oauth_signin(
            provider.id,
            {"user_id": subject, "email": f"{subject}@example.invalid", "name": subject},
            {"access_token": "other-provider-token", "state": json.dumps({})},
        )

    def test_other_provider_uses_native_portal_template(self) -> None:
        website = self.env.ref("base.default_website")
        if site_scope := website._fields.get("auth_signup_uninvited"):
            website[site_scope.name] = False
        self.env["ir.config_parameter"].sudo().set_str("auth_signup.invitation_scope", "b2c")

        self._select_existing_users()
        login = self._other_provider_signin("other-portal")

        user = self.Users.search([("login", "=", login)])
        self.assertTrue(user.active)
        self.assertTrue(user.share)
        self.assertTrue(user.has_group("base.group_portal"))
        self.assertFalse(user.has_group("base.group_user"))
        self.assertEqual(user.oauth_provider_id, self.env.ref("auth_oauth.provider_openerp"))

    @mute_logger("odoo.addons.authentik_sso.models.res_users")
    def test_other_provider_keeps_native_invitation_requirement(self) -> None:
        with self.assertRaises(AccessDenied):
            self._other_provider_signin("other-uninvited")

        self.assertFalse(self.Users.search([("login", "=", "other-uninvited@example.invalid")]))

    def test_existing_other_provider_keeps_its_groups(self) -> None:
        provider = self.env.ref("auth_oauth.provider_openerp")
        user = self.Users.create(
            {
                "name": "Other Provider Staff",
                "login": "existing-other@example.invalid",
                "oauth_provider_id": provider.id,
                "oauth_uid": "existing-other",
            }
        )
        groups = user.group_ids

        login = self._other_provider_signin("existing-other")

        self.assertEqual(login, user.login)
        self.assertEqual(user.group_ids, groups)
        self.assertEqual(user.sudo().oauth_access_token, "other-provider-token")

    def _select_existing_users(self) -> None:
        self.env["ir.config_parameter"].sudo().set_str(AUTHENTIK_CALLBACK_MODE_PARAM, EXISTING_USER_MODE)

    def _user_auth_state(self) -> list[dict]:
        return (
            self.Users.sudo()
            .with_context(active_test=False)
            .search([])
            .read(["oauth_provider_id", "oauth_uid", "oauth_access_token", "group_ids", "all_group_ids"])
        )

    def _assert_callback_refused(self, claims: dict[str, object], token: str | None = None) -> None:
        before = self._user_auth_state()
        with TestCase.assertRaises(self, AccessDenied):
            self._signin(claims, access_token="refused-token", token=token)
        self.env.invalidate_all()
        self.assertEqual(self._user_auth_state(), before)

    def _callback(
        self,
        userinfo: dict[str, object],
        *,
        session: dict[str, str] | None = None,
        access_token: str = "callback-token",
        id_token: str | None = None,
        published_keys: dict[str, object] | None = None,
        provider: "odoo.model.auth_oauth_provider | None" = None,
    ) -> tuple[str, str, str]:
        browser = SimpleNamespace(session={AUTHENTIK_NONCE_SESSION_KEY: "session-nonce"} if session is None else session)
        if id_token is None:
            id_token = self.site_signer.id_token(application_claims(SITE_ISSUER, SITE_CLIENT_ID, access_token))
        params = {"access_token": access_token, "state": "{}", **({"id_token": id_token} if id_token else {})}
        with (
            patch.object(res_users_module, "request", browser, create=True),
            patch.object(type(self.Users), "_auth_oauth_rpc", return_value=dict(userinfo)),
            patch.object(
                type(self.Users),
                "_authentik_published_keys",
                side_effect=lambda url: self._keys_published_at(url) if published_keys is None else published_keys,
            ),
        ):
            return self.Users.with_user(SUPERUSER_ID).auth_oauth((provider or self.provider).id, params)

    def test_token_from_another_sign_in_is_refused_for_linked_user(self) -> None:
        user = self.Users.create(
            {
                "name": "Linked Staff",
                "login": "linked.staff@example.test",
                "oauth_provider_id": self.provider.id,
                "oauth_uid": "linked",
            }
        )
        with TestCase.assertRaises(self, AccessDenied):
            self._callback({"sub": "linked", "email": user.login, "groups": ["Engineering"], "nonce": "other-sign-in-nonce"})
        self.assertFalse(user.sudo().oauth_access_token)

    def test_token_from_another_sign_in_is_refused_before_verified_email_link(self) -> None:
        self._select_existing_users()
        user = self.Users.create({"name": "Unlinked Staff", "login": "unlinked.staff@example.test"})
        before = self._user_auth_state()
        claims = {"sub": "unlinked", "email": user.login, "email_verified": True, "nonce": "other-sign-in-nonce"}
        with TestCase.assertRaises(self, AccessDenied):
            self._callback(claims)
        self.env.invalidate_all()
        self.assertEqual(self._user_auth_state(), before)

    def test_callback_needs_the_nonce_this_session_started_with(self) -> None:
        user = self.Users.create(
            {"name": "Nonce Staff", "login": "nonce.staff@example.test", "oauth_provider_id": self.provider.id, "oauth_uid": "nonce"}
        )
        claims = {"sub": "nonce", "email": user.login, "groups": ["Engineering"]}
        for label, userinfo, session in (
            ("token without nonce", claims, None),
            ("session never started sign-in", {**claims, "nonce": "session-nonce"}, {}),
            ("non-ASCII nonce", {**claims, "nonce": "session-nonc\u00e9"}, None),
        ):
            with self.subTest(label), TestCase.assertRaises(self, AccessDenied):
                self._callback(userinfo, session=session)
        self.assertFalse(user.sudo().oauth_access_token)

        session = {AUTHENTIK_NONCE_SESSION_KEY: "session-nonce"}
        with TestCase.assertRaises(self, AccessDenied):
            self._callback({**claims, "nonce": "other-sign-in-nonce"}, session=session, access_token="stray-token")
        _, login, token = self._callback({**claims, "nonce": "session-nonce"}, session=session)
        self.assertEqual((login, token, user.sudo().oauth_access_token), (user.login, "callback-token", "callback-token"))
        with TestCase.assertRaises(self, AccessDenied):
            self._callback({**claims, "nonce": "session-nonce"}, session=session, access_token="replayed-token")
        self.assertEqual(user.sudo().oauth_access_token, "callback-token")

    def _keys_published_at(self, url: str) -> dict[str, object]:
        self.key_addresses_read.append(url)
        signer = {f"{SITE_ISSUER}jwks/": self.site_signer, f"{OTHER_ISSUER}jwks/": self.other_signer}.get(url)
        return signer.published_keys() if signer else {"keys": []}

    def _assert_id_token_refused(self, label: str, id_token: str, userinfo: dict[str, object]) -> None:
        before = self._user_auth_state()
        session = {AUTHENTIK_NONCE_SESSION_KEY: "session-nonce"}
        with self.subTest(label), TestCase.assertRaises(self, AccessDenied):
            self._callback(userinfo, session=session, id_token=id_token)
        self.env.invalidate_all()
        self.assertEqual(self._user_auth_state(), before)
        self.assertEqual(session, {AUTHENTIK_NONCE_SESSION_KEY: "session-nonce"})

    @mute_logger("odoo.addons.authentik_sso.models.res_users")
    def test_token_issued_to_another_application_is_refused_for_linked_and_verified_email_users(self) -> None:
        linked = self.Users.create(
            {"name": "App Staff", "login": "app.staff@example.test", "oauth_provider_id": self.provider.id, "oauth_uid": "app"}
        )
        unlinked = self.Users.create({"name": "App Email", "login": "app.email@example.test"})
        other_application = application_claims(OTHER_ISSUER, "another-client", "callback-token")
        for mode, user in ((PROVISION_MODE, linked), (EXISTING_USER_MODE, linked), (EXISTING_USER_MODE, unlinked)):
            self.env["ir.config_parameter"].sudo().set_str(AUTHENTIK_CALLBACK_MODE_PARAM, mode)
            userinfo = {
                "sub": user.oauth_uid or "app-email",
                "email": user.login,
                "email_verified": True,
                "groups": ["Engineering"],
                "nonce": "session-nonce",
            }
            self._assert_id_token_refused(f"{mode} {user.login}", self.other_signer.id_token(other_application), userinfo)
            self.key_addresses_read.clear()
            _, login, _ = self._callback(userinfo)
            self.assertEqual(login, user.login)
            self.assertEqual(self.key_addresses_read, [f"{SITE_ISSUER}jwks/"])

    @mute_logger("odoo.addons.authentik_sso.models.res_users")
    def test_renamed_authentik_provider_still_requires_an_id_token_for_its_client(self) -> None:
        renamed = self.provider.copy({"name": "Authentik (earlier name)"})
        user = self.Users.create(
            {"name": "Old Link", "login": "old.link@example.test", "oauth_provider_id": renamed.id, "oauth_uid": "old"}
        )
        userinfo = {"sub": "old", "email": user.login, "groups": ["Engineering"], "nonce": "session-nonce"}
        other_application = self.other_signer.id_token(application_claims(OTHER_ISSUER, "another-client", "callback-token"))
        with TestCase.assertRaises(self, AccessDenied):
            self._callback(userinfo, id_token=other_application, provider=renamed)
        self.env.invalidate_all()
        self.assertFalse(user.sudo().oauth_access_token)

    @mute_logger("odoo.addons.authentik_sso.models.res_users")
    def test_id_token_must_be_signed_for_this_site_and_this_access_token(self) -> None:
        user = self.Users.create(
            {"name": "Token Staff", "login": "token.staff@example.test", "oauth_provider_id": self.provider.id, "oauth_uid": "tok"}
        )
        userinfo = {"sub": "tok", "email": user.login, "groups": ["Engineering"], "nonce": "session-nonce"}
        claims = application_claims(SITE_ISSUER, SITE_CLIENT_ID, "callback-token")
        site_token = self.site_signer.id_token(claims)
        header, payload, _ = site_token.split(".")
        forged_payload = self.site_signer.id_token({**claims, "sub": "someone-else"}).split(".")[1]
        signature = site_token.split(".")[2]
        huge_expiry = self.site_signer.id_token({**claims, "exp": 10**400}).split(".")[1]
        deeply_nested = urlsafe_b64encode(b"[" * 100_000).rstrip(b"=").decode("ascii")
        for label, id_token in (
            ("no ID token", ""),
            ("unsigned token", f"{header}.{payload}."),
            (
                "signed by a key Authentik does not publish",
                self.other_signer.id_token(claims, header={"alg": "RS256", "kid": "this-site-key"}),
            ),
            ("claims changed after signing", f"{header}.{forged_payload}.{signature}"),
            ("expiry too large for a float", f"{header}.{huge_expiry}.{signature}"),
            ("deeply nested claims", f"{header}.{deeply_nested}.{signature}"),
            ("HMAC signature", self.site_signer.id_token(claims, header={"alg": "HS256", "kid": "this-site-key"})),
            ("issued for another access token", self.site_signer.id_token({**claims, "at_hash": "AAAAAAAAAAAAAAAAAAAAAA"})),
            ("no access-token hash", self.site_signer.id_token({k: v for k, v in claims.items() if k != "at_hash"})),
            ("issued to another client", self.site_signer.id_token({**claims, "aud": "another-client"})),
            ("authorized for another client", self.site_signer.id_token({**claims, "azp": "another-client"})),
            (
                "issued by another Authentik",
                self.site_signer.id_token({**claims, "iss": "https://other.example.test/application/o/this-site/"}),
            ),
            ("expired", self.site_signer.id_token({**claims, "exp": int(time.time()) - 3600})),
        ):
            self._assert_id_token_refused(label, id_token, userinfo)
        self.assertEqual(self._callback(userinfo, id_token=site_token)[1], user.login)

    def test_application_without_rsa_key_refuses_sign_in_with_an_error(self) -> None:
        user = self.Users.create(
            {"name": "Keyless Staff", "login": "keyless@example.test", "oauth_provider_id": self.provider.id, "oauth_uid": "keyless"}
        )
        userinfo = {"sub": "keyless", "email": user.login, "groups": ["Engineering"], "nonce": "session-nonce"}
        claims = application_claims(SITE_ISSUER, SITE_CLIENT_ID, "callback-token")
        secret_signed_token = self.site_signer.id_token(claims, header={"alg": "HS256", "typ": "JWT"})
        for label, published in (
            ("no keys", {"keys": []}),
            ("only a non-RSA key", {"keys": [{**self.site_signer.public_key(), "kty": "EC"}]}),
        ):
            with (
                self.subTest(label),
                self.assertLogs(res_users_module.__name__, "ERROR") as logs,
                TestCase.assertRaises(self, AccessDenied),
            ):
                self._callback(userinfo, id_token=secret_signed_token, published_keys=published)
            self.assertIn(f"application {SITE_ISSUER} publishes no RSA signing key", logs.output[0])
        self.assertFalse(user.sudo().oauth_access_token)

    def test_product_callback_mode_survives_provider_settings_apply(self) -> None:
        user = self.Users.create({"name": "Product Staff", "login": "product-staff@example.test"})
        groups = (user.group_ids, user.all_group_ids)
        user_count = self.Users.with_context(active_test=False).search_count([])
        claims = {"sub": "product-staff", "email": user.login, "email_verified": True, "groups": ["Engineering"]}

        with patch.object(type(self.Users), "_authentik_callback_mode", EXISTING_USER_MODE, create=True):
            self._select_existing_users()
            self.env["authentik.sso.config"].apply_from_values(
                {"base_url": "https://auth.example.test", "client_id": "fixture-only"}
            )
            self.assertEqual(self.env["ir.config_parameter"].sudo().get_str(AUTHENTIK_CALLBACK_MODE_PARAM), PROVISION_MODE)

            self.assertEqual(self._signin(claims), user.login)

        self.assertEqual((user.oauth_provider_id, user.oauth_uid), (self.provider, claims["sub"]))
        self.assertEqual((user.group_ids, user.all_group_ids), groups)
        self.assertEqual(self.Users.with_context(active_test=False).search_count([]), user_count)

    def test_existing_mode_links_by_login_or_email_and_refreshes_only_token(self) -> None:
        self._select_existing_users()
        for field in ("login", "email"):
            address = f"staff.{field}@example.test"
            user = self.Users.create({"name": field, "login": field, field: address})
            count = self.Users.with_context(active_test=False).search_count([])
            direct, effective = user.group_ids, user.all_group_ids
            claims = {"sub": field, "email": address.upper(), "email_verified": True, "groups": ["Engineering"]}
            self.assertEqual(self._signin(claims), user.login)
            self.assertEqual(
                (user.oauth_provider_id, user.oauth_uid, user.sudo().oauth_access_token), (self.provider, field, "token-1")
            )
            self.assertEqual((user.group_ids, user.all_group_ids), (direct, effective))
            self.assertEqual(self._signin({"sub": field}, access_token="repeat"), user.login)
            self.assertEqual(user.sudo().oauth_access_token, "repeat")
            self.assertEqual((user.group_ids, user.all_group_ids), (direct, effective))
            self.assertEqual(self.Users.with_context(active_test=False).search_count([]), count)

    def test_existing_mode_requires_a_linked_portal_subject_and_explicit_mapping(self) -> None:
        self._select_existing_users()
        user = self.Users.create(
            {"name": "Local Portal", "login": "local-client@example.test", "group_ids": [Command.set(self.portal_group.ids)]}
        )
        claims = {"sub": "local-client", "email": user.login, "email_verified": True, "groups": ["Clients"]}
        self._assert_callback_refused(claims)
        staff = self.Users.create({"name": "Local Staff", "login": "local-staff@example.test"})
        self._assert_callback_refused({**claims, "email": staff.login})
        user.write({"oauth_provider_id": self.provider.id, "oauth_uid": claims["sub"]})
        self._assert_callback_refused({**claims, "groups": ["Unmapped"]})
        self.assertEqual(self._signin(claims), user.login)

        self.assertEqual(self._signin({"sub": "local-client", "groups": ["Clients"]}, access_token="repeat"), user.login)
        self.assertEqual(user.sudo().oauth_access_token, "repeat")
        self.assertEqual(user.group_ids, self.portal_group)
        self.assertTrue(user.has_group("base.group_portal"))
        self.assertFalse(user.has_group("base.group_user"))

    @mute_logger("odoo.addons.authentik_sso.models.res_users")
    def test_existing_mode_requires_one_available_user_and_raw_verified_email(self) -> None:
        self._select_existing_users()
        address = "staff@example.test"
        user = self.Users.create({"name": "Candidate", "login": address})
        claims = {"sub": "fixture-subject", "email": address, "email_verified": True}
        for altered in (
            {"sub": None},
            {"email": None, "preferred_username": address},
            {"email": [address]},
            {"email_verified": "true"},
            {"email_verified": False},
            {"email": "unknown@example.test"},
        ):
            with self.subTest(altered=altered):
                self._assert_callback_refused({**claims, **altered})
        user.write({"oauth_provider_id": self.env.ref("auth_oauth.provider_openerp").id, "oauth_uid": claims["sub"]})
        self._assert_callback_refused(claims)
        user.write({"oauth_provider_id": False, "oauth_uid": False})
        other = self.Users.create({"name": "Duplicate", "login": "duplicate", "email": address})
        self._assert_callback_refused(claims)
        other.active = False
        self.provider.enabled = False
        self._assert_callback_refused(claims)
        self.provider.enabled = True
        self.assertEqual(self._signin(claims), user.login)

    def test_existing_mode_denies_ineligible_subject_before_considering_email(self) -> None:
        self._select_existing_users()
        address = "available@example.test"
        self.Users.create({"name": "Eligible", "login": address})
        other = self.Users.create({"name": "Other", "login": "other@example.test"})
        for role in ("archived", "portal"):
            if role == "archived":
                other.active = False
            else:
                other.write({"active": True, "group_ids": [Command.set(self.env.ref("base.group_portal").ids)]})
            self._assert_callback_refused({"sub": role, "email": other.login, "email_verified": True})
            other.write({"oauth_provider_id": self.provider.id, "oauth_uid": role})
            self._assert_callback_refused({"sub": role, "email": address, "email_verified": True})
            other.write({"oauth_provider_id": False, "oauth_uid": False})

    def test_existing_mode_leaves_invitation_and_reset_for_native_flows(self) -> None:
        self._select_existing_users()
        user = self.Users.create({"name": "Invited staff", "login": "invited@example.test"})
        claims = {"sub": "invited", "email": user.login, "email_verified": True}
        for kind in ("signup", "reset"):
            user.partner_id.signup_prepare(kind)
            token = user.partner_id._generate_signup_token()
            self._assert_callback_refused(claims, token)
            user.write({"oauth_provider_id": self.provider.id, "oauth_uid": claims["sub"]})
            self._assert_callback_refused(claims, token)
            self.assertEqual(user.partner_id.signup_type, kind)
            login, _ = self.Users.signup({"password": "fixture-only-password"}, token)
            self.assertEqual(login, user.login)
            self.assertFalse(user.partner_id.signup_type)
            user.write({"oauth_provider_id": False, "oauth_uid": False})

    def test_invalid_stored_callback_mode_refuses_before_writes(self) -> None:
        self.env["ir.config_parameter"].sudo().set_str(AUTHENTIK_CALLBACK_MODE_PARAM, "unknown")
        self._assert_callback_refused({"sub": "new", "email": "new@example.test", "email_verified": True})

    def test_invalid_declared_callback_mode_refuses_before_writes(self) -> None:
        with patch.object(type(self.Users), "_authentik_callback_mode", "unknown"):
            self._assert_callback_refused({"sub": "new", "email": "new@example.test", "email_verified": True})

    def test_validated_callback_links_only_after_provider_accepts(self) -> None:
        self._select_existing_users()
        user = self.Users.create({"name": "Valid subject", "login": "validated@example.test"})
        before = self._user_auth_state()
        with TestCase.assertRaises(self, AccessDenied):
            self._callback({"nonce": "session-nonce"})
        self.env.invalidate_all()
        self.assertEqual(self._user_auth_state(), before)
        claims = {"sub": "validated", "email": user.login, "email_verified": True, "nonce": "session-nonce"}
        _, login, token = self._callback(claims)
        self.assertEqual((login, token, user.oauth_uid), (user.login, "callback-token", "validated"))

    def test_invited_signup_remains_available_to_provisioning_and_other_providers(self) -> None:
        users = self.Users.with_user(SUPERUSER_ID).with_context(host_id=self.env.ref("base.default_website").id)
        for provider in (self.provider, self.env.ref("auth_oauth.provider_openerp")):
            if provider != self.provider:
                self._select_existing_users()
            address = f"invited-{provider.id}@example.test"
            partner = self.env["res.partner"].create({"name": "Invited", "email": address})
            partner.signup_prepare()
            params = {"access_token": "fixture-token", "state": json.dumps({"t": partner._generate_signup_token()})}
            login = users._auth_oauth_signin(provider.id, {"user_id": "invited", "email": address}, params)
            self.assertEqual(login, address)
            self.assertEqual(partner.user_ids.oauth_provider_id, provider)
            self.assertFalse(partner.signup_type)
