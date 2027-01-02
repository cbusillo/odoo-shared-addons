from __future__ import annotations

import base64
import binascii
import hmac
import os
import time
from collections.abc import Iterator, Mapping
from datetime import datetime
from urllib.parse import quote

import requests
from odoo import api

API_URL = "https://api.resend.com"
API_KEY_VARIABLE = "RESEND_INBOUND_API_KEY"
WEBHOOK_SIGNING_VARIABLE = "RESEND_INBOUND_WEBHOOK_SECRET"
USER_AGENT = "odoo-mail-resend-inbound"
SIGNATURE_TOLERANCE_SECONDS = 300
API_TIMEOUT_SECONDS = 30
DOWNLOAD_TIMEOUT_SECONDS = 120
PAGE_SIZE = 100


def is_production(env: api.Environment) -> bool:
    neutralized = env["ir.config_parameter"].sudo().get_bool("database.is_neutralized")
    return os.environ.get("PLATFORM_INSTANCE") == "prod" and not neutralized


def is_live(env: api.Environment) -> bool:
    return is_production(env) and bool(_secret(API_KEY_VARIABLE))


def is_webhook_open(env: api.Environment) -> bool:
    return is_live(env) and bool(_signing_key())


def is_signature_valid(headers: Mapping[str, str], body: bytes) -> bool:
    message_id = headers.get("svix-id", "")
    timestamp = headers.get("svix-timestamp", "")
    if not message_id or not timestamp.isdecimal() or abs(int(time.time()) - int(timestamp)) > SIGNATURE_TOLERANCE_SECONDS:
        return False
    signed = f"{message_id}.{timestamp}.".encode() + body
    expected = b"v1," + base64.b64encode(hmac.digest(_signing_key(), signed, "sha256"))
    return any(hmac.compare_digest(expected, candidate.encode()) for candidate in headers.get("svix-signature", "").split())


def received_email(resend_id: str) -> dict:
    return _get(f"/emails/receiving/{quote(resend_id, safe='')}")


def received_email_ids(since: datetime | None) -> Iterator[list[str]]:
    parameters: dict[str, str | int] = {"limit": PAGE_SIZE}
    if since:
        parameters["start_date"] = f"{since.isoformat()}Z"
    while True:
        page = _get("/emails/receiving", parameters)
        yield [received["id"] for received in page["data"]]
        if not page["has_more"]:
            return
        parameters["after"] = page["data"][-1]["id"]


def download(url: str) -> bytes:
    if not url.startswith("https://"):
        message = "The original message must be downloaded over HTTPS"
        raise ValueError(message)
    try:
        response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=DOWNLOAD_TIMEOUT_SECONDS)
    except requests.RequestException as error:
        message = f"Downloading the original message failed: {type(error).__name__}"
        raise ConnectionError(message) from None
    if response.status_code != requests.codes.ok or not response.content:
        message = f"Downloading the original message failed with status {response.status_code}"
        raise ConnectionError(message)
    return response.content


def _get(path: str, parameters: dict[str, str | int] | None = None) -> dict:
    headers = {"User-Agent": USER_AGENT, "Authorization": f"Bearer {_secret(API_KEY_VARIABLE)}"}
    response = requests.get(f"{API_URL}{path}", params=parameters, headers=headers, timeout=API_TIMEOUT_SECONDS)
    response.raise_for_status()
    return response.json()


def _signing_key() -> bytes:
    try:
        return base64.b64decode(_secret(WEBHOOK_SIGNING_VARIABLE).removeprefix("whsec_"), validate=True)
    except binascii.Error:
        return b""


def _secret(variable: str) -> str:
    return os.environ.get(variable, "").strip()
