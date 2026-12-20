import json
import urllib.parse
import urllib.request
from collections.abc import Sequence
from typing import Any

from odoo.addons.ebay_connector_core.services.ebay_client import HttpAnswer


def answer(status: int, body: dict[str, Any]) -> HttpAnswer:
    return HttpAnswer(status, json.dumps(body).encode())


def sent_form(request: urllib.request.Request) -> dict[str, list[str]]:
    if not isinstance(request.data, bytes):
        raise AssertionError("The request carried no form")
    return urllib.parse.parse_qs(request.data.decode())


class FakeSend:
    def __init__(self, answers: Sequence[HttpAnswer]) -> None:
        self._answers = list(answers)
        self.requests: list[urllib.request.Request] = []

    def __call__(self, request: urllib.request.Request) -> HttpAnswer:
        self.requests.append(request)
        return self._answers.pop(0)
