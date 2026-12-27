import os

from odoo.addons.environment_banner.launchplane_origin import launchplane_origin

WELCOME_SESSION_KEY = "house_standard.assistant_welcome"


def is_testing_lane() -> bool:
    return os.environ.get("PLATFORM_INSTANCE") == "testing"


def house_assistant_origin() -> str | None:
    if os.environ.get("PLATFORM_INSTANCE") in {"testing", "preview"}:
        return launchplane_origin()
    return None
