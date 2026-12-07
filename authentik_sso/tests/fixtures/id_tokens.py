import json
import time
from base64 import urlsafe_b64encode
from hashlib import sha256

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.hashes import SHA256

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
        "azp": client_id,
        "sub": "subject",
        "iat": now,
        "exp": now + TOKEN_LIFETIME_SECONDS,
        "at_hash": oidc_access_token_hash(access_token),
    }
    return {**claims, **changes}
