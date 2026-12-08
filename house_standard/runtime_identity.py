import json
import os

RUNTIME_ENV = "LAUNCHPLANE_RUNTIME_IDENTITY_JSON"


def _runtime_identity() -> dict[str, object]:
    try:
        identity = json.loads(os.environ.get(RUNTIME_ENV) or "null")
    except json.JSONDecodeError:
        return {}
    return identity if isinstance(identity, dict) else {}


def is_testing_or_preview_lane() -> bool:
    identity = _runtime_identity()
    instance = identity.get("instance")
    if not isinstance(instance, str) or not instance.strip() or instance.strip().casefold() in {"prod", "production"}:
        return False
    kind = identity.get("environment_kind")
    return kind == "preview" or (kind == "stable" and instance == "testing")
