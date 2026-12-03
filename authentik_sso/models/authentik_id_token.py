import base64
import hashlib
import hmac
import json
import math
import time
from urllib.parse import urlsplit

import requests
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

_RSA_ALGORITHMS: dict[str, tuple[type[hashes.HashAlgorithm], str]] = {
    "RS256": (hashes.SHA256, "sha256"),
    "RS384": (hashes.SHA384, "sha384"),
    "RS512": (hashes.SHA512, "sha512"),
}


def _decode_token_part(value: str) -> bytes:
    padding_size = (-len(value)) % 4
    return base64.b64decode(value + ("=" * padding_size), altchars=b"-_", validate=True)


def _token_parts(id_token: str) -> tuple[dict[str, object], dict[str, object], bytes, bytes]:
    encoded_header, encoded_claims, encoded_signature = id_token.split(".")
    header = json.loads(_decode_token_part(encoded_header))
    claims = json.loads(_decode_token_part(encoded_claims))
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise ValueError("Invalid ID token objects")
    return header, claims, f"{encoded_header}.{encoded_claims}".encode(), _decode_token_part(encoded_signature)


def _jwks_url(issuer: object, validation_endpoint: str) -> str:
    if not isinstance(issuer, str) or not issuer:
        raise ValueError("Missing ID token issuer")
    issuer_url = urlsplit(issuer)
    validation_url = urlsplit(validation_endpoint)
    if (
        issuer_url.scheme.lower() != validation_url.scheme.lower()
        or issuer_url.hostname != validation_url.hostname
        or issuer_url.port != validation_url.port
    ):
        raise ValueError("Unexpected ID token issuer")
    if issuer_url.scheme.lower() != "https" and issuer_url.hostname not in {"127.0.0.1", "::1", "localhost"}:
        raise ValueError("Insecure ID token issuer")
    if issuer_url.query or issuer_url.fragment:
        raise ValueError("Invalid ID token issuer")
    issuer_path = [part for part in issuer_url.path.split("/") if part]
    if issuer_path[:2] != ["application", "o"]:
        raise ValueError("Invalid Authentik issuer")
    if len(issuer_path) != 3:
        raise ValueError("Invalid Authentik issuer")
    return f"{issuer.rstrip('/')}/jwks/"


def _signing_key(jwks_url: str, header: dict[str, object]) -> dict[str, object]:
    kid = header.get("kid")
    algorithm = header.get("alg")
    if not isinstance(kid, str) or algorithm not in _RSA_ALGORITHMS:
        raise ValueError("Unsupported ID token header")
    response = requests.get(jwks_url, timeout=10)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list):
        raise ValueError("Invalid JWKS response")
    matching = [key for key in payload["keys"] if isinstance(key, dict) and key.get("kid") == kid]
    if len(matching) != 1:
        raise ValueError("ID token signing key not found")
    key = matching[0]
    if key.get("kty") != "RSA" or key.get("use", "sig") != "sig" or key.get("alg", algorithm) != algorithm:
        raise ValueError("Invalid ID token signing key")
    return key


def _verify_signature(
    header: dict[str, object],
    key: dict[str, object],
    signing_input: bytes,
    signature: bytes,
) -> str:
    algorithm = str(header["alg"])
    cryptography_hash, token_hash_name = _RSA_ALGORITHMS[algorithm]
    modulus = int.from_bytes(_decode_token_part(str(key["n"])), "big")
    exponent = int.from_bytes(_decode_token_part(str(key["e"])), "big")
    public_key = rsa.RSAPublicNumbers(exponent, modulus).public_key()
    public_key.verify(signature, signing_input, padding.PKCS1v15(), cryptography_hash())
    return token_hash_name


def _audiences(value: object) -> set[str]:
    if isinstance(value, str) and value:
        return {value}
    if isinstance(value, list) and value and all(isinstance(item, str) and item for item in value):
        return set(value)
    raise ValueError("Invalid ID token audience")


def _validate_claims(
    claims: dict[str, object],
    *,
    client_id: str,
    nonce: str,
    access_token: str,
    token_hash_name: str,
) -> None:
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        raise ValueError("Missing ID token subject")
    audiences = _audiences(claims.get("aud"))
    authorized_party = claims.get("azp")
    if client_id not in audiences or (authorized_party is not None and authorized_party != client_id):
        raise ValueError("ID token was issued to another application")
    if len(audiences) > 1 and authorized_party != client_id:
        raise ValueError("ID token has no matching authorized party")
    if claims.get("nonce") != nonce:
        raise ValueError("ID token nonce mismatch")

    now = time.time()
    expiration = claims.get("exp")
    issued_at = claims.get("iat")
    if (
        isinstance(expiration, bool)
        or not isinstance(expiration, (int, float))
        or not math.isfinite(expiration)
        or expiration <= now
        or isinstance(issued_at, bool)
        or not isinstance(issued_at, (int, float))
        or not math.isfinite(issued_at)
        or issued_at > now + 60
    ):
        raise ValueError("Invalid ID token lifetime")

    digest = hashlib.new(token_hash_name, access_token.encode()).digest()
    expected_access_token_hash = base64.urlsafe_b64encode(digest[: len(digest) // 2]).rstrip(b"=").decode()
    access_token_hash = claims.get("at_hash")
    if not isinstance(access_token_hash, str) or not hmac.compare_digest(access_token_hash, expected_access_token_hash):
        raise ValueError("ID token access-token hash mismatch")


def verify_authentik_id_token(
    id_token: object,
    *,
    access_token: object,
    client_id: object,
    nonce: object,
    validation_endpoint: object,
) -> dict[str, object]:
    if not isinstance(id_token, str) or not id_token:
        raise ValueError("Missing Authentik ID token")
    if not isinstance(access_token, str) or not access_token:
        raise ValueError("Missing Authentik access token")
    if not isinstance(client_id, str) or not client_id:
        raise ValueError("Missing Authentik client ID")
    if not isinstance(nonce, str) or not nonce:
        raise ValueError("Missing Authentik callback nonce")
    if not isinstance(validation_endpoint, str) or not validation_endpoint:
        raise ValueError("Missing Authentik callback value")
    try:
        header, claims, signing_input, signature = _token_parts(id_token)
        key = _signing_key(_jwks_url(claims.get("iss"), validation_endpoint), header)
        token_hash_name = _verify_signature(header, key, signing_input, signature)
        _validate_claims(
            claims,
            client_id=client_id,
            nonce=nonce,
            access_token=access_token,
            token_hash_name=token_hash_name,
        )
    except (
        InvalidSignature,
        KeyError,
        TypeError,
        ValueError,
        requests.RequestException,
    ) as error:
        raise ValueError("Invalid Authentik ID token") from error
    return claims
