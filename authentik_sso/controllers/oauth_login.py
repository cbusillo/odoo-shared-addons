import json
import logging
import secrets

import werkzeug.urls
import werkzeug.utils
from odoo import http
from odoo.addons.auth_oauth.controllers.main import OAuthLogin as BaseOAuthLogin
from odoo.addons.authentik_sso.models.authentik_config import (
    AUTHENTIK_NONCE_SESSION_KEY,
    AUTHENTIK_PROVIDER_NAME_PARAM,
    DEFAULT_PROVIDER_NAME,
)
from odoo.addons.web.controllers.session import Session
from odoo.addons.web.controllers.utils import ensure_db
from odoo.api import Environment
from odoo.http import Response, request
from werkzeug.exceptions import BadRequest

_logger = logging.getLogger(__name__)


def _authentik_provider_name(env: Environment) -> str:
    raw_value = env["ir.config_parameter"].sudo().get_str(AUTHENTIK_PROVIDER_NAME_PARAM) or ""
    cleaned = raw_value.strip()
    return cleaned or DEFAULT_PROVIDER_NAME


def _pending_sign_in_nonce() -> str:
    # noinspection PyUnresolvedReferences
    session = request.session
    nonce = session.get(AUTHENTIK_NONCE_SESSION_KEY) or secrets.token_urlsafe(16)
    session[AUTHENTIK_NONCE_SESSION_KEY] = nonce
    return nonce


def _build_authentik_auth_link(
    provider: dict[str, object],
    state: dict[str, object],
    redirect_url: str,
) -> str:
    nonce = _pending_sign_in_nonce()
    params = {
        "response_type": "id_token token",
        "client_id": provider["client_id"],
        "redirect_uri": redirect_url,
        "scope": provider["scope"],
        "state": json.dumps(state),
        "nonce": nonce,
    }
    return f"{provider['auth_endpoint']}?{werkzeug.urls.url_encode(params)}"


def _build_oauth_state(provider_id: int) -> dict[str, object]:
    redirect = request.params.get("redirect") or "web"
    parsed_redirect = werkzeug.urls.url_parse(redirect)
    is_absolute_redirect = bool(parsed_redirect.scheme and parsed_redirect.netloc)
    if not redirect.startswith("//") and not is_absolute_redirect:
        redirect = f"{request.httprequest.url_root}{redirect[1:] if redirect[0] == '/' else redirect}"
    state = {
        "d": request.session.db,
        "p": provider_id,
        "r": werkzeug.urls.url_quote_plus(redirect),
    }
    token = request.params.get("token")
    if token:
        state["t"] = token
    return state


def _uses_staff_entry(destination: str) -> bool:
    path = destination.partition("?")[0]
    if path not in ("/odoo", "/web", "/web/") and not path.startswith(("/odoo/", "/scoped_app/")):
        return False
    return request.env["ir.config_parameter"].sudo().get_bool("authentik_sso.staff_login_only")


class AuthentikSession(Session):
    @http.route()
    def logout(self, redirect: str = "/odoo") -> Response:
        response = super().logout(redirect)
        if request.env is not None and _uses_staff_entry(redirect):
            return request.redirect_query(
                "/web/login", {"redirect": redirect, "message": request.env._("You have signed out of Odoo.")}
            )
        return response


class AuthentikOAuthLogin(BaseOAuthLogin):
    def list_providers(self) -> list[dict[str, object]]:
        providers = super().list_providers()
        if not providers:
            return providers
        authentik_provider_name = _authentik_provider_name(request.env)
        for provider in providers:
            if provider.get("name") != authentik_provider_name:
                continue
            auth_endpoint = provider.get("auth_endpoint")
            client_id = provider.get("client_id")
            scope = provider.get("scope")
            if not auth_endpoint or not client_id or not scope:
                _logger.warning(
                    "Authentik provider missing required values; leaving auth_link unchanged.",
                )
                continue
            redirect_url = request.httprequest.url_root + "auth_oauth/signin"
            state = self.get_state(provider)
            provider["auth_link"] = _build_authentik_auth_link(provider, state, redirect_url)
            provider["authentik_staff_provider"] = True
        return providers

    @http.route()
    def web_login(self, *args: object, **kwargs: object) -> Response:
        response = super().web_login(*args, **kwargs)
        if not response.is_qweb or response.qcontext.get("token"):
            return response
        if not _uses_staff_entry(response.qcontext.get("redirect") or ""):
            return response
        context = response.qcontext
        provider = next((item for item in context["providers"] if item.get("authentik_staff_provider")), {})
        # noinspection PyUnresolvedReferences
        if provider and request.httprequest.method == "GET" and not (context.get("error") or context.get("message")):
            return request.redirect(provider["auth_link"], local=False)
        context.update(authentik_staff_entry=True, staff_provider=provider)
        return response

    @http.route("/authentik/login", type="http", auth="none", sitemap=False)
    def authentik_login(self, **_kwargs: object) -> object:
        ensure_db()
        provider_name = _authentik_provider_name(request.env)
        provider = (
            request.env["auth.oauth.provider"]
            .sudo()
            .search(
                [
                    ("enabled", "=", True),
                    ("name", "=", provider_name),
                ],
                limit=1,
            )
        )
        if not provider:
            raise BadRequest()
        state = _build_oauth_state(provider.id)
        redirect_url = request.httprequest.url_root + "auth_oauth/signin"
        provider_data = {
            "auth_endpoint": provider.auth_endpoint,
            "client_id": provider.client_id,
            "scope": provider.scope,
            "name": provider.name,
        }
        auth_link = _build_authentik_auth_link(provider_data, state, redirect_url)
        return werkzeug.utils.redirect(auth_link, 303)
