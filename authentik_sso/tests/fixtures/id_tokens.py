import json
import time
from base64 import urlsafe_b64encode
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.hashes import SHA256
from odoo.addons.authentik_sso.models.id_token import authentik_issuer_prefix

TOKEN_LIFETIME_SECONDS = 300


def _encode(data: bytes) -> str:
    return urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _encode_number(value: int) -> str:
    return _encode(value.to_bytes((value.bit_length() + 7) // 8))


def _encode_json(value: dict[str, object]) -> str:
    return _encode(json.dumps(value).encode())


def oidc_access_token_hash(access_token: str) -> str:
    return _encode(sha256(access_token.encode("ascii")).digest()[:16])


class AuthentikSigner:
    def __init__(self, key_id: str) -> None:
        self.key_id = key_id
        self._private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def public_key(self) -> dict[str, str]:
        numbers = self._private_key.public_key().public_numbers()
        return {
            "kty": "RSA",
            "alg": "RS256",
            "use": "sig",
            "kid": self.key_id,
            "n": _encode_number(numbers.n),
            "e": _encode_number(numbers.e),
        }

    def published_keys(self) -> dict[str, object]:
        return {"keys": [self.public_key()]}

    def id_token(self, claims: dict[str, object], *, header: dict[str, object] | None = None) -> str:
        signed_part = f"{_encode_json(header or {'alg': 'RS256', 'typ': 'JWT', 'kid': self.key_id})}.{_encode_json(claims)}"
        # noinspection PyTypeChecker
        signature = self._private_key.sign(signed_part.encode("ascii"), PKCS1v15(), SHA256())
        return f"{signed_part}.{_encode(signature)}"


def application_claims(issuer: str, client_id: str, access_token: str, **changes: object) -> dict[str, object]:
    now = int(time.time())
    claims: dict[str, object] = {
        "iss": issuer,
        "aud": client_id,
        "sub": "subject",
        "iat": now,
        "exp": now + TOKEN_LIFETIME_SECONDS,
        "at_hash": oidc_access_token_hash(access_token),
    }
    return {**claims, **changes}


TEST_APPLICATION_SLUG = "odoo-tests"


class SignedAuthentikCallback:
    def __init__(self, provider: "odoo.model.auth_oauth_provider") -> None:
        self.issuer = f"{authentik_issuer_prefix(provider.auth_endpoint or '')}{TEST_APPLICATION_SLUG}/"
        self.client_id = provider.client_id or ""
        self.signer = AuthentikSigner(f"{TEST_APPLICATION_SLUG}-key")
        self._users_class = type(provider.env["res.users"])

    def params(self, access_token: str, state: str) -> dict[str, str]:
        id_token = self.signer.id_token(application_claims(self.issuer, self.client_id, access_token))
        return {"state": state, "access_token": access_token, "id_token": id_token}

    @contextmanager
    def publishing_keys(self) -> Iterator[None]:
        with patch.object(self._users_class, "_authentik_published_keys", side_effect=self._keys_published_at):
            yield

    def _keys_published_at(self, url: str) -> dict[str, object]:
        return self.signer.published_keys() if url == f"{self.issuer}jwks/" else {"keys": []}
