from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final
from urllib.parse import urlencode

from .ebay_buyer import BUYER_SCOPES, EbayBuyerClient
from .ebay_client import (
    PRODUCTION,
    EbayApplication,
    EbayConnectionError,
    EbayCredentials,
    Send,
    application_permitted,
    exchange_authorization_code,
    require_granted_scopes,
)

if TYPE_CHECKING:
    from odoo.api import Environment

BUYER_GRANT_PARAMETER: Final = "ebay_connector_core.buyer_grant"
BUYER_CONSENT_SESSION: Final = "ebay_connector_core.buyer_consent"
BUYER_CALLBACK_PATH: Final = "/ebay/buyer/oauth/callback"
BUYER_CONSENT_MAX_AGE: Final = 600


@dataclass(frozen=True, repr=False)
class BuyerConsent:
    application: EbayApplication
    runame: str

    def consent_url(self, state: str) -> str:
        query = urlencode(
            {
                "client_id": self.application.client_id,
                "redirect_uri": self.runame,
                "response_type": "code",
                "scope": " ".join(BUYER_SCOPES),
                "state": state,
                "prompt": "login",
            }
        )
        return f"https://auth.ebay.com/oauth2/authorize?{query}"

    def exchange(self, code: str) -> str:
        token = exchange_authorization_code(self.application, code, self.runame)
        refresh_token = token.get("refresh_token")
        require_granted_scopes(token, BUYER_SCOPES)
        if not isinstance(refresh_token, str) or not refresh_token.strip():
            raise EbayConnectionError("eBay did not issue a buyer refresh token")
        return refresh_token


def buyer_consent(env: Environment) -> BuyerConsent | None:
    application = EbayApplication(
        PRODUCTION, os.environ.get("EBAY_BUYER_CLIENT_ID", "").strip(), os.environ.get("EBAY_BUYER_CLIENT_SECRET", "").strip()
    )
    runame = os.environ.get("EBAY_BUYER_RUNAME", "").strip()
    if not runame or not application_permitted(application):
        return None
    if env["ir.config_parameter"].sudo().get_bool("database.is_neutralized"):
        return None
    return BuyerConsent(application, runame)


def save_buyer_grant(env: Environment, consent: BuyerConsent, refresh_token: str) -> None:
    env["ir.config_parameter"].sudo().set_str(
        BUYER_GRANT_PARAMETER, json.dumps({"client_id": consent.application.client_id, "refresh_token": refresh_token})
    )


def buyer_client(env: Environment, *, send: Send | None = None) -> EbayBuyerClient | None:
    consent = buyer_consent(env)
    if consent is None:
        return None
    stored = env["ir.config_parameter"].sudo().get_str(BUYER_GRANT_PARAMETER)
    if not stored:
        return None
    try:
        grant = json.loads(stored)
    except ValueError:
        return None
    application = consent.application
    if not isinstance(grant, dict) or grant.get("client_id") != application.client_id:
        return None
    refresh_token = grant.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token.strip():
        return None
    return EbayBuyerClient(
        EbayCredentials(application.environment, application.client_id, application.client_secret, refresh_token), send=send
    )
