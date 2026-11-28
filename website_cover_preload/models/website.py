import re

from lxml import html
from odoo import models

_BACKGROUND_IMAGE = re.compile(
    r"""(?:^|;)\s*background-image\s*:\s*url\(\s*(?P<quote>["']?)(?P<url>(?:/|https?://)[^\s"'\\<>]+?)(?P=quote)\s*\)\s*(?=;|$)""",
    re.IGNORECASE,
)
_BACKGROUND = re.compile(r"(?:^|;)\s*background(?:-image)?\s*:", re.IGNORECASE)
_HIDDEN = {"d-none", "o_snippet_invisible", "o_snippet_mobile_invisible", "o_snippet_desktop_invisible"}


def _can_preload(element: html.HtmlElement) -> bool:
    classes = set(element.get("class", "").split())
    return (
        not classes & _HIDDEN
        and not any(name.startswith("d-") and not name.startswith("d-print-") and name.endswith("-none") for name in classes)
        and "hidden" not in element.attrib
        and "data-invisible" not in element.attrib
        and not re.search(r"(?:^|;)\s*display\s*:\s*none\b", element.get("style", ""), re.IGNORECASE)
    )


class Website(models.Model):
    _inherit = "website"

    @staticmethod
    def _first_cover_image_url(body: str) -> str | None:
        if "s_cover" not in body:
            return None
        fragment = html.fragment_fromstring(body, create_parent="div")
        wraps = fragment.xpath("./*[1][@id='wrap']")
        if not wraps or (fragment.text or "").strip():
            return None
        wrap = wraps[0]
        first = wrap.xpath("./*[1][self::section]")
        if not first or (wrap.text or "").strip() or not _can_preload(wrap):
            return None
        cover = first[0]
        if "s_cover" not in cover.classes or not _can_preload(cover):
            return None
        backgrounds = cover.xpath("./span | ./span/span")
        layers = [cover, *(span for span in backgrounds if "s_parallax_bg" in span.classes)]
        styled_layers = [layer for layer in layers if _BACKGROUND.search(layer.get("style", ""))]
        if len(styled_layers) != 1:
            return None
        background = styled_layers[0]
        if not _can_preload(background) or not _can_preload(background.getparent()):
            return None
        style = background.get("style", "")
        match = _BACKGROUND_IMAGE.search(style)
        if not match or len(_BACKGROUND.findall(style)) != 1:
            return None
        url = match["url"]
        if not match["quote"] and ("(" in url or ")" in url):
            return None
        return url
