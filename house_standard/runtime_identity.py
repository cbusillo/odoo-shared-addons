import json
import os

RUNTIME_ENV = "LAUNCHPLANE_RUNTIME_IDENTITY_JSON"
PLATFORM_ENV = "PLATFORM_INSTANCE"


def _runtime_identity() -> dict[str, object]:
    try:
        identity = json.loads(os.environ.get(RUNTIME_ENV) or "null")
    except json.JSONDecodeError:
        return {}
    return identity if isinstance(identity, dict) else {}


def is_testing_lane() -> bool:
    identity = _runtime_identity()
    return (
        identity.get("environment_kind") == "stable"
        and identity.get("instance") == "testing"
        and os.environ.get(PLATFORM_ENV, "").strip() == "testing"
    )
