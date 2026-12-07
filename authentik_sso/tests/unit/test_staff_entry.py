import json
from unittest.mock import patch
from urllib.parse import parse_qs, unquote_plus, urlencode, urlsplit

from lxml import html
from odoo.tests import HttpCase, tagged

from ..fixtures.id_tokens import AuthentikSigner, application_claims


@tagged("post_install", "-at_install")
class TestStaffEntry(HttpCase):
    def test_staff_entry_selects_only_configured_provider(self) -> None:
        self.env["authentik.sso.config"].apply_from_values(
            {"provider_name": "Staff SSO", "client_id": "staff", "base_url": "https://id.example.invalid"}
        )
        self.env["auth.oauth.provider"].create(
            {
                "name": "Another provider",
                "enabled": True,
                "client_id": "other",
                "auth_endpoint": "https://other.example.invalid/authorize",
                "validation_endpoint": "https://other.example.invalid/userinfo",
                "body": "Another account",
            }
        )
        parameters = self.env["ir.config_parameter"]
        parameters.set_bool("authentik_sso.staff_login_only", False)
        self.assertTrue(html.fromstring(self.url_open("/odoo").content).xpath("//input[@name='password']"))
        parameters.set_bool("authentik_sso.staff_login_only", True)
        for route in ("/odoo", "/odoo/contacts?view=list", "/web", "/web/", "/scoped_app/calendar"):
            with self.subTest(route=route):
                entry = self.url_open(route, allow_redirects=False)
                login = self.url_open(entry.headers["Location"], allow_redirects=False)
                self.assertEqual(login.status_code, 303)
                provider = urlsplit(login.headers["Location"])
                self.assertEqual(provider.hostname, "id.example.invalid")
                query = parse_qs(provider.query)
                self.assertEqual(query["client_id"], ["staff"])
                state = json.loads(query["state"][0])
                self.assertEqual(unquote_plus(state["r"]).rstrip("?"), self.base_url() + route)

        for destination in ("/odoo", "/scoped_app/calendar"):
            with self.subTest(logout=destination):
                self.authenticate("admin", "admin")
                logout = self.url_open("/web/session/logout", data={"csrf_token": self.csrf_token(), "redirect": destination})
                signed_out = html.fromstring(logout.content)
                self.assertTrue(signed_out.xpath("//*[@role='status' and normalize-space()]"))
                self.assertFalse(signed_out.xpath("//input[@name='password']"))
                (retry_link,) = signed_out.xpath("//a[contains(@href, 'id.example.invalid')]/@href")
                retry_state = json.loads(parse_qs(urlsplit(retry_link).query)["state"][0])
                self.assertEqual(unquote_plus(retry_state["r"]), self.base_url() + destination)

        error_page = html.fromstring(self.url_open("/web/login?redirect=/odoo&oauth_error=2").content)
        self.assertTrue(error_page.xpath("//*[@role='alert' and normalize-space()]"))
        self.assertTrue(error_page.xpath("//a[contains(@href, 'id.example.invalid')]"))
        self.assertFalse(error_page.xpath("//input[@name='password'] | //a[contains(@href, 'other.example.invalid')]"))

        for url in ("/web/login", "/web/login?redirect=/my", "/web/login?redirect=/shop", "/web/login?redirect=/odoo&token=fixture"):
            with self.subTest(url=url):
                document = html.fromstring(self.url_open(url).content)
                self.assertTrue(document.xpath("//input[@name='password']"))
                self.assertTrue(document.xpath("//a[contains(@href, 'other.example.invalid')]"))

        self.env["auth.oauth.provider"].search([("name", "=", "Staff SSO")]).enabled = False
        staff = html.fromstring(self.url_open("/odoo").content)
        self.assertTrue(staff.xpath("//*[@role='alert' and normalize-space()]"))
        self.assertFalse(staff.xpath("//input[@name='password'] | //a[contains(@href, 'other.example.invalid')]"))

    def test_signin_completes_only_in_the_browser_that_started_it(self) -> None:
        self.env["authentik.sso.config"].apply_from_values(
            {"provider_name": "Staff SSO", "client_id": "staff", "base_url": "https://id.example.invalid"}
        )
        provider = self.env["auth.oauth.provider"].search([("name", "=", "Staff SSO")])
        user = self.env["res.users"].create(
            {"name": "Browser Staff", "login": "browser.staff@example.test", "oauth_provider_id": provider.id, "oauth_uid": "staff"}
        )
        start = urlsplit(self.url_open("/authentik/login", allow_redirects=False).headers["Location"])
        query = parse_qs(start.query)
        self.assertEqual(start.hostname, "id.example.invalid")
        self.assertEqual(query["response_type"], ["id_token token"])
        signer = AuthentikSigner("staff-key")
        issuer = "https://id.example.invalid/application/o/staff-app/"
        claims = application_claims(issuer, "staff", "browser-token")
        callback_values = {"access_token": "browser-token", "id_token": signer.id_token(claims), "state": query["state"][0]}
        callback = "/auth_oauth/signin?" + urlencode(callback_values)
        userinfo = {"sub": "staff", "email": user.login, "nonce": query["nonce"][0]}
        users = type(self.env["res.users"])

        with (
            patch.object(users, "_auth_oauth_rpc", side_effect=lambda *_args: dict(userinfo)),
            patch.object(
                users,
                "_authentik_published_keys",
                side_effect=lambda url: signer.published_keys() if url == f"{issuer}jwks/" else {"keys": []},
            ),
        ):
            starting_browser = self.opener.cookies.copy()
            self.opener.cookies.clear()
            replayed = self.url_open(callback, allow_redirects=False)
            self.assertIn("oauth_error=3", replayed.headers["Location"])
            self.env.invalidate_all()
            self.assertFalse(user.sudo().oauth_access_token)

            self.opener.cookies.clear()
            self.opener.cookies.update(starting_browser)
            signed_in = self.url_open(callback, allow_redirects=False)
        self.assertEqual(signed_in.status_code, 303)
        self.assertNotIn("oauth_error", signed_in.headers["Location"])
        self.env.invalidate_all()
        self.assertEqual(user.sudo().oauth_access_token, "browser-token")
        session_info = self.make_jsonrpc_request("/web/session/get_session_info")
        self.assertEqual(session_info["uid"], user.id)
