import json
import os

RUNTIME_ENV = "LAUNCHPLANE_RUNTIME_IDENTITY_JSON"
PLATFORM_ENV = "PLATFORM_INSTANCE"
PRODUCTION_NAMES = {"prod", "production"}


def _runtime_identity() -> dict[str, object]:
    try:
        identity = json.loads(os.environ.get(RUNTIME_ENV) or "null")
    except json.JSONDecodeError:
        return {}
    return identity if isinstance(identity, dict) else {}


def is_testing_or_preview_lane() -> bool:
    identity = _runtime_identity()
    instance = identity.get("instance")
    if not isinstance(instance, str) or not instance.strip():
        return False
    kind = identity.get("environment_kind")
    platform_instance = os.environ.get(PLATFORM_ENV, "").strip()
    if kind == "stable" and instance == "testing":
        return platform_instance == "testing"
    if kind == "preview" and instance.strip().casefold() not in PRODUCTION_NAMES | {"testing"}:
        return platform_instance == "preview"
    return False
