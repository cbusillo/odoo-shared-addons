import re
from typing import Final

REST_ITEM_ID: Final = re.compile(r"v1\|([0-9]{1,19})\|([0-9]{1,19})")
LEGACY_ITEM_ID: Final = re.compile(r"[0-9]{1,19}")


def listing_number(reference: str | None) -> str | None:
    if not reference:
        return None
    if rest_id := REST_ITEM_ID.fullmatch(reference):
        return rest_id[1]
    return reference if LEGACY_ITEM_ID.fullmatch(reference) else None


def listing_url(reference: str | None) -> str | None:
    if not (number := listing_number(reference)):
        return None
    url = f"https://www.ebay.com/itm/{number}"
    if reference and (rest_id := REST_ITEM_ID.fullmatch(reference)) and rest_id[2] != "0":
        return f"{url}?var={rest_id[2]}"
    return url
