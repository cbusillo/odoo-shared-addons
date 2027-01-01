import base64
import json
from email.message import EmailMessage
from email.utils import make_msgid

import requests
from odoo.addons.mail_resend_inbound import resend_api

LIVE_ENVIRONMENT = {
    "PLATFORM_INSTANCE": "prod",
    resend_api.API_KEY_VARIABLE: "re_made_up",
    resend_api.WEBHOOK_SIGNING_VARIABLE: f"whsec_{base64.b64encode(b'made-up-webhook-secret').decode()}",
}


def message(
    to: str,
    sender: str = "Sam Sender <sam@sender.example.com>",
    subject: str = "Made-up claim",
    message_id: str | None = None,
    attachments: int = 0,
    references: str | None = None,
) -> bytes:
    mail = EmailMessage()
    mail["From"] = sender
    mail["To"] = to
    mail["Subject"] = subject
    mail["Message-Id"] = message_id or make_msgid(domain="sender.example.com")
    if references:
        mail["References"] = references
    mail.set_content("Please see the attached files.")
    for number in range(attachments):
        mail.add_attachment(f"row,{number}\n".encode(), maintype="text", subtype="csv", filename=f"claim-{number}.csv")
    return mail.as_bytes()


class FakeResponse:
    def __init__(self, status_code: int, content: bytes = b"") -> None:
        self.status_code = status_code
        self.content = content

    def json(self) -> dict:
        return json.loads(self.content)

    def raise_for_status(self) -> None:
        if self.status_code >= requests.codes.bad_request:
            detail = f"{self.status_code} from Resend"
            raise requests.HTTPError(detail)


class FakeResend:
    def __init__(self) -> None:
        self.received: dict[str, dict] = {}
        self.originals: dict[str, bytes] = {}
        self.unavailable: set[str] = set()
        self.calls: list[tuple[str, dict]] = []

    def receive(self, resend_id: str, original: bytes, **details: object) -> None:
        url = f"https://files.example.com/{resend_id}"
        self.received[resend_id] = {"id": resend_id, "raw": {"download_url": url}, **details}
        self.originals[url] = original

    def get(self, url: str, params: dict | None = None, **_options: object) -> FakeResponse:
        self.calls.append((url, dict(params or {})))
        if url in self.unavailable:
            return FakeResponse(500)
        if url in self.originals:
            return FakeResponse(200, self.originals[url])
        if url == f"{resend_api.API_URL}/emails/receiving":
            return self._page(dict(params or {}))
        resend_id = url.rsplit("/", 1)[1]
        return FakeResponse(200, json.dumps(self.received[resend_id]).encode())

    def _page(self, params: dict) -> FakeResponse:
        ids = list(self.received)
        start = ids.index(params["after"]) + 1 if "after" in params else 0
        end = start + params["limit"]
        if f"page {start}" in self.unavailable:
            return FakeResponse(500)
        page = {"data": [{"id": resend_id} for resend_id in ids[start:end]], "has_more": end < len(ids)}
        return FakeResponse(200, json.dumps(page).encode())
