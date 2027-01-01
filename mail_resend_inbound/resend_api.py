from __future__ import annotations

import base64
import hmac
import os
import time
from collections.abc import Iterator, Mapping
from datetime import datetime
from urllib.parse import quote

import requests

API_URL = "https://api.resend.com"
API_KEY_VARIABLE = "RESEND_INBOUND_API_KEY"
WEBHOOK_SECRET_VARIABLE = "RESEND_INBOUND_WEBHOOK_SECRET"
USER_AGENT = "odoo-mail-resend-inbound"
SIGNATURE_TOLERANCE_SECONDS = 300
API_TIMEOUT_SECONDS = 30
DOWNLOAD_TIMEOUT_SECONDS = 120
PAGE_SIZE = 100


def is_live(env: "odoo.api.Environment") -> bool:
    return (
        os.environ.get("PLATFORM_INSTANCE") == "prod"
        and not env["ir.config_parameter"].sudo().get_bool("database.is_neutralized")
        and bool(_secret(API_KEY_VARIABLE))
        and bool(_secret(WEBHOOK_SECRET_VARIABLE))
    )


def is_signature_valid(headers: Mapping[str, str], body: bytes) -> bool:
    message_id = headers.get("svix-id", "")
    timestamp = headers.get("svix-timestamp", "")
    if not message_id or not timestamp.isdecimal() or abs(int(time.time()) - int(timestamp)) > SIGNATURE_TOLERANCE_SECONDS:
        return False
    key = base64.b64decode(_secret(WEBHOOK_SECRET_VARIABLE).removeprefix("whsec_"))
    signed = f"{message_id}.{timestamp}.".encode() + body
    expected = b"v1," + base64.b64encode(hmac.digest(key, signed, "sha256"))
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
        raise ValueError("The original message must be downloaded over HTTPS")
    try:
        response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=DOWNLOAD_TIMEOUT_SECONDS)
    except requests.RequestException as error:
        raise ConnectionError(f"Downloading the original message failed: {type(error).__name__}") from None
    if response.status_code != 200 or not response.content:
        raise ConnectionError(f"Downloading the original message failed with status {response.status_code}")
    return response.content


def _get(path: str, parameters: dict[str, str | int] | None = None) -> dict:
    headers = {"User-Agent": USER_AGENT, "Authorization": f"Bearer {_secret(API_KEY_VARIABLE)}"}
    response = requests.get(f"{API_URL}{path}", params=parameters, headers=headers, timeout=API_TIMEOUT_SECONDS)
    response.raise_for_status()
    return response.json()


def _secret(variable: str) -> str:
    return os.environ.get(variable, "").strip()
