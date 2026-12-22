from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from http import HTTPStatus
from typing import Any, ClassVar, Final, NamedTuple, Self

REQUEST_TIMEOUT_SECONDS: Final = 30
TOKEN_EXPIRY_MARGIN_SECONDS: Final = 60
TRANSACTION_PAGE_LIMIT: Final = 200
ORDER_IDS_PER_REQUEST: Final = 50
TOKEN_PATH: Final = "/identity/v1/oauth2/token"
TRANSACTION_PATH: Final = "/sell/finances/v1/transaction"
ORDER_PATH: Final = "/sell/fulfillment/v1/order"
MARKETPLACE_ID: Final = "EBAY_US"
SCOPE_PREFIX: Final = "https://api.ebay.com/oauth/api_scope/"
# https://developer.ebay.com/api-docs/static/oauth-scopes.html
SELLER_SCOPES: Final = (f"{SCOPE_PREFIX}sell.fulfillment.readonly", f"{SCOPE_PREFIX}sell.finances")


@dataclass(frozen=True)
class EbayHosts:
    api: str
    finances: str
    graphql: str | None = None


SANDBOX: Final = "sandbox"
PRODUCTION: Final = "production"
ENVIRONMENT_HOSTS: Final[Mapping[str, EbayHosts]] = {
    SANDBOX: EbayHosts(api="https://api.sandbox.ebay.com", finances="https://apiz.sandbox.ebay.com"),
    PRODUCTION: EbayHosts(api="https://api.ebay.com", finances="https://apiz.ebay.com", graphql="https://graphqlapi.ebay.com"),
}
ERROR_ID: Final = re.compile(r"[0-9]{1,12}")
OAUTH_ERRORS: Final = frozenset(
    ("invalid_request", "invalid_client", "invalid_grant", "unauthorized_client", "unsupported_grant_type", "invalid_scope")
)


@dataclass(frozen=True)
class EbayCredentialKeys:
    environment: str
    client_id: str
    client_secret: str
    refresh_token: str


SELLER_CREDENTIAL_KEYS: Final = EbayCredentialKeys(
    environment="EBAY_ENVIRONMENT",
    client_id="EBAY_CLIENT_ID",
    client_secret="EBAY_CLIENT_SECRET",
    refresh_token="EBAY_REFRESH_TOKEN",
)


@dataclass(frozen=True)
class EbayApplication:
    environment: str
    client_id: str
    client_secret: str

    def __repr__(self) -> str:
        return f"{type(self).__name__}(environment={self.environment!r})"


@dataclass(frozen=True, repr=False)
class EbayCredentials(EbayApplication):
    refresh_token: str


class EbayConnectionError(Exception):
    pass


def application_permitted(application: EbayApplication) -> bool:
    return (
        application.environment in ENVIRONMENT_HOSTS
        and (application.environment != PRODUCTION or os.environ.get("PLATFORM_INSTANCE", "").strip() == "prod")
        and bool(application.client_id.strip() and application.client_secret.strip())
    )


def _connection_permitted(credentials: EbayCredentials) -> bool:
    return application_permitted(credentials) and bool(credentials.refresh_token.strip())


class HttpAnswer(NamedTuple):
    status: int
    body: bytes


Send = Callable[[urllib.request.Request], HttpAnswer]


class EbayApiError(Exception):
    def __init__(self, status: int, path: str, error_ids: Sequence[str]) -> None:
        self.status = status
        self.path = path
        self.error_ids = tuple(error_ids)
        super().__init__(f"eBay answered {status} for {path} ({', '.join(self.error_ids) or 'no error id'})")


class EbayOAuthClient:
    _credential_keys: ClassVar[EbayCredentialKeys | None] = None
    _scopes: ClassVar[tuple[str, ...]]

    @classmethod
    def from_environment(cls, *, send: Send | None = None) -> Self | None:
        keys = cls._credential_keys
        if keys is None:
            return None
        credentials = EbayCredentials(
            environment=os.environ.get(keys.environment, "").strip(),
            client_id=os.environ.get(keys.client_id, "").strip(),
            client_secret=os.environ.get(keys.client_secret, "").strip(),
            refresh_token=os.environ.get(keys.refresh_token, "").strip(),
        )
        if not _connection_permitted(credentials):
            return None
        return cls(credentials, send=send)

    def __init__(self, credentials: EbayCredentials, send: Send | None = None) -> None:
        if not _connection_permitted(credentials):
            raise EbayConnectionError("No eBay connection this instance may use is configured")
        self._credentials = credentials
        self._hosts = ENVIRONMENT_HOSTS[credentials.environment]
        self._send = send
        self._access_token = ""
        self._access_token_expires_at = 0.0

    @property
    def environment(self) -> str:
        return self._credentials.environment

    def _request_json(self, request: urllib.request.Request, path: str, *, exact_amounts: bool = False) -> dict[str, Any]:
        return _json_or_raise(self._request(request), path, exact_amounts=exact_amounts)

    def _request(self, request: urllib.request.Request, *, timeout: float = REQUEST_TIMEOUT_SECONDS) -> HttpAnswer:
        if not _connection_permitted(self._credentials):
            raise EbayConnectionError("No eBay connection this instance may use is configured")
        destination = urllib.parse.urlsplit(request.full_url)
        if f"{destination.scheme}://{destination.netloc}" not in (self._hosts.api, self._hosts.finances, self._hosts.graphql):
            raise EbayConnectionError("The request is outside the configured eBay environment")
        return self._send(request) if self._send else _send_over_https(request, timeout=timeout)

    def _current_access_token(self) -> str:
        if self._access_token and time.monotonic() < self._access_token_expires_at:
            return self._access_token
        token = self._request_json(self._token_request(), TOKEN_PATH)
        require_granted_scopes(token, self._scopes)
        access_token = token.get("access_token")
        if not isinstance(access_token, str) or re.fullmatch(r"[!-~]+", access_token) is None:
            raise EbayApiError(HTTPStatus.OK, TOKEN_PATH, ())
        try:
            expires_in = float(token.get("expires_in") or 0)
        except (TypeError, ValueError, OverflowError):
            raise EbayApiError(HTTPStatus.OK, TOKEN_PATH, ()) from None
        self._access_token = access_token
        self._access_token_expires_at = time.monotonic() + expires_in - TOKEN_EXPIRY_MARGIN_SECONDS
        return self._access_token

    def _token_request(self) -> urllib.request.Request:
        return _oauth_token_request(
            self._credentials,
            {"grant_type": "refresh_token", "refresh_token": self._credentials.refresh_token, "scope": " ".join(self._scopes)},
        )


class EbayReadClient(EbayOAuthClient):
    _credential_keys = SELLER_CREDENTIAL_KEYS
    _scopes = SELLER_SCOPES

    def iter_transactions(self, booked_from: datetime, booked_to: datetime) -> Iterator[dict[str, Any]]:
        date_filter = f"transactionDate:[{_ebay_timestamp(booked_from)}..{_ebay_timestamp(booked_to)}]"
        offset = 0
        while True:
            page = self._get(
                self._hosts.finances,
                TRANSACTION_PATH,
                {"filter": date_filter, "limit": str(TRANSACTION_PAGE_LIMIT), "offset": str(offset)},
            )
            transactions = page.get("transactions") or []
            yield from transactions
            offset += len(transactions)
            if len(transactions) < TRANSACTION_PAGE_LIMIT:
                return

    def get_orders(self, order_ids: Sequence[str]) -> list[dict[str, Any]]:
        orders: list[dict[str, Any]] = []
        for start in range(0, len(order_ids), ORDER_IDS_PER_REQUEST):
            batch = order_ids[start : start + ORDER_IDS_PER_REQUEST]
            page = self._get(self._hosts.api, ORDER_PATH, {"orderIds": ",".join(batch)})
            orders.extend(page.get("orders") or [])
        return orders

    def _get(self, host: str, path: str, params: Mapping[str, str]) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{host}{path}?{urllib.parse.urlencode(params)}",
            method="GET",
            headers={
                "Authorization": f"Bearer {self._current_access_token()}",
                "Accept": "application/json",
                "X-EBAY-C-MARKETPLACE-ID": MARKETPLACE_ID,
            },
        )
        return self._request_json(request, path)


def require_granted_scopes(token: Mapping[str, Any], required: Sequence[str]) -> None:
    if "scope" not in token:
        return
    scopes = token["scope"]
    if not isinstance(scopes, str) or not set(required).issubset(scopes.split()):
        raise EbayConnectionError("eBay did not grant the required OAuth scopes")


def exchange_authorization_code(application: EbayApplication, code: str, runame: str, *, send: Send | None = None) -> dict[str, Any]:
    request = _oauth_token_request(application, {"grant_type": "authorization_code", "code": code, "redirect_uri": runame})
    return _json_or_raise((send or _send_over_https)(request), TOKEN_PATH)


def _oauth_token_request(application: EbayApplication, form: Mapping[str, str]) -> urllib.request.Request:
    if not application_permitted(application):
        raise EbayConnectionError("No eBay application this instance may use is configured")
    basic_credentials = f"{application.client_id}:{application.client_secret}".encode()
    return urllib.request.Request(
        f"{ENVIRONMENT_HOSTS[application.environment].api}{TOKEN_PATH}",
        method="POST",
        data=urllib.parse.urlencode(form).encode(),
        headers={
            "Authorization": f"Basic {base64.b64encode(basic_credentials).decode()}",
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
    )


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_request_details: object, **_named_details: object) -> None:
        return None


_OPENER: Final = urllib.request.build_opener(_RefuseRedirects)


def _send_over_https(request: urllib.request.Request, *, timeout: float = REQUEST_TIMEOUT_SECONDS) -> HttpAnswer:
    if request.type != "https":
        raise EbayConnectionError("eBay requests require HTTPS")
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return HttpAnswer(response.status, response.read())
    except urllib.error.HTTPError as refused:
        with refused:
            return HttpAnswer(refused.code, refused.read())


def _ebay_timestamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _json_or_raise(answer: HttpAnswer, path: str, *, exact_amounts: bool = False) -> dict[str, Any]:
    if not HTTPStatus.OK <= answer.status < HTTPStatus.MULTIPLE_CHOICES:
        raise EbayApiError(answer.status, path, _error_ids(answer.body))
    if not answer.body:
        return {}
    try:
        payload = json.loads(answer.body, parse_float=Decimal if exact_amounts else float)
    except ValueError:
        raise EbayApiError(answer.status, path, ()) from None
    if not isinstance(payload, dict):
        raise EbayApiError(answer.status, path, ())
    return payload


def _error_ids(body: bytes) -> list[str]:
    try:
        error_body = json.loads(body)
    except ValueError:
        return []
    if not isinstance(error_body, dict):
        return []
    errors = error_body.get("errors")
    reported = [
        error_body.get("error"),
        *(error.get("errorId") for error in (errors if isinstance(errors, list) else []) if isinstance(error, dict)),
    ]
    return [
        str(error_id)
        for error_id in reported
        if isinstance(error_id, (str, int)) and (ERROR_ID.fullmatch(str(error_id)) or error_id in OAUTH_ERRORS)
    ]
