import os
import re
from urllib.parse import urlsplit

HTTPS_ORIGIN = re.compile(r"https://(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:.]+])(?::[0-9]+)?")


def launchplane_origin() -> str | None:
    origin = os.environ.get("LAUNCHPLANE_ORIGIN", "")
    if not HTTPS_ORIGIN.fullmatch(origin):
        return None
    try:
        _port = urlsplit(origin).port
    except ValueError:
        return None
    return origin
