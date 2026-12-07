import json
import math
import re
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections.abc import Callable
from hashlib import sha256
from hmac import compare_digest

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers
from cryptography.hazmat.primitives.hashes import SHA256

AUTHENTIK_APPLICATIONS_PATH = "/application/o/"
AUTHORIZE_ENDPOINT_NAME = "authorize/"
CLOCK_SKEW_SECONDS = 60
TOKEN_PART = re.compile(r"[A-Za-z0-9_-]+")
APPLICATION_SLUG = r"[A-Za-z0-9_-]+/"

PublishedKeys = Callable[[str], object]


class IdTokenRefused(ValueError):
    pass


class NoRsaSigningKey(IdTokenRefused):
    pass


def is_authentik_authorize_endpoint(authorize_endpoint: str) -> bool:
    return authorize_endpoint.endswith(AUTHENTIK_APPLICATIONS_PATH + AUTHORIZE_ENDPOINT_NAME)


def authentik_issuer_prefix(authorize_endpoint: str) -> str:
    if not is_authentik_authorize_endpoint(authorize_endpoint):
        raise IdTokenRefused("the provider's authorization endpoint is not an Authentik endpoint")
    return authorize_endpoint.removesuffix(AUTHORIZE_ENDPOINT_NAME)


def verified_id_token_claims(
    id_token: object,
    access_token: object,
    *,
    client_id: str,
    issuer_prefix: str,
    published_keys: PublishedKeys,
    now: float | None = None,
) -> dict[str, object]:
    signed_part, signature, header, claims = _split_token(id_token)
    issuer = _issuer_on_this_authentik(claims, issuer_prefix)
    _require_this_audience(claims, client_id)
    _require_unexpired(claims, time.time() if now is None else now)
    _require_access_token_binding(claims, access_token)
    signing_key = _signing_key(published_keys(f"{issuer}jwks/"), header, issuer)
    _verify_signature(signing_key, signed_part, signature)
    return claims


def _access_token_hash(access_token: str) -> str:
    digest = sha256(access_token.encode("ascii")).digest()
    return urlsafe_b64encode(digest[: len(digest) // 2]).rstrip(b"=").decode("ascii")


def _decode_part(part: str) -> bytes:
    return urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _decode_json_part(part: str) -> dict[str, object]:
    try:
        value = json.loads(_decode_part(part))
    except (ValueError, RecursionError) as error:
        raise IdTokenRefused("the ID token is not valid JSON") from error
    if not isinstance(value, dict):
        raise IdTokenRefused("the ID token is not a JSON object")
    return value


def _split_token(id_token: object) -> tuple[bytes, bytes, dict[str, object], dict[str, object]]:
    parts = id_token.split(".") if isinstance(id_token, str) else []
    if len(parts) != 3 or not all(TOKEN_PART.fullmatch(part) for part in parts):
        raise IdTokenRefused("the sign-in has no well-formed ID token")
    header_part, claims_part, signature_part = parts
    signed_part = f"{header_part}.{claims_part}".encode("ascii")
    return signed_part, _decode_part(signature_part), _decode_json_part(header_part), _decode_json_part(claims_part)


def _issuer_on_this_authentik(claims: dict[str, object], issuer_prefix: str) -> str:
    issuer = claims.get("iss")
    if not isinstance(issuer, str) or not re.fullmatch(re.escape(issuer_prefix) + APPLICATION_SLUG, issuer):
        raise IdTokenRefused("the ID token was not issued by this site's Authentik")
    return issuer


def _published_rsa_keys(key_set: object) -> dict[object, dict[str, str]]:
    entries = key_set.get("keys") if isinstance(key_set, dict) else None
    if not isinstance(entries, list):
        return {}
    return {
        entry.get("kid"): entry
        for entry in entries
        if isinstance(entry, dict)
        and entry.get("kty") == "RSA"
        and entry.get("use", "sig") == "sig"
        and entry.get("alg", "RS256") == "RS256"
        and isinstance(entry.get("kid", ""), str)
        and isinstance(entry.get("n"), str)
        and isinstance(entry.get("e"), str)
    }


def _signing_key(key_set: object, header: dict[str, object], issuer: str) -> dict[str, str]:
    rsa_keys = _published_rsa_keys(key_set)
    if not rsa_keys:
        raise NoRsaSigningKey(issuer)
    if header.get("alg") != "RS256":
        raise IdTokenRefused("the ID token is not signed with RS256")
    key_id = header.get("kid")
    if key_id is None and len(rsa_keys) == 1:
        return next(iter(rsa_keys.values()))
    signing_key = rsa_keys.get(key_id) if isinstance(key_id, str) else None
    if signing_key is None:
        raise IdTokenRefused("the ID token names no key this Authentik application publishes")
    return signing_key


def _verify_signature(signing_key: dict[str, str], signed_part: bytes, signature: bytes) -> None:
    try:
        public_key = RSAPublicNumbers(
            e=int.from_bytes(_decode_part(signing_key["e"])),
            n=int.from_bytes(_decode_part(signing_key["n"])),
        ).public_key()
        public_key.verify(signature, signed_part, PKCS1v15(), SHA256())
    except (InvalidSignature, ValueError) as error:
        raise IdTokenRefused("the ID token's signature does not match its Authentik application's key") from error


def _require_this_audience(claims: dict[str, object], client_id: str) -> None:
    audience = claims.get("aud")
    if not client_id or audience not in (client_id, [client_id]) or claims.get("azp", client_id) != client_id:
        raise IdTokenRefused("the ID token was issued to another Authentik application")


def _require_unexpired(claims: dict[str, object], now: float) -> None:
    expires = claims.get("exp")
    if (
        isinstance(expires, bool)
        or not isinstance(expires, (int, float))
        or (isinstance(expires, float) and not math.isfinite(expires))
        or expires + CLOCK_SKEW_SECONDS < now
    ):
        raise IdTokenRefused("the ID token has expired")


def _require_access_token_binding(claims: dict[str, object], access_token: object) -> None:
    claimed_hash = claims.get("at_hash")
    if (
        not isinstance(access_token, str)
        or not access_token
        or not access_token.isascii()
        or not isinstance(claimed_hash, str)
        or not compare_digest(claimed_hash.encode(), _access_token_hash(access_token).encode())
    ):
        raise IdTokenRefused("the ID token does not belong to this access token")
