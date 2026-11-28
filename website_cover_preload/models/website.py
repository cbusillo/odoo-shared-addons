import re

from lxml import html
from markupsafe import Markup
from odoo import models

_VIEWPORT = re.compile(r'<meta\s+name="viewport"[^>]*>', re.IGNORECASE)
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
        and element.get("data-visibility") != "conditional"
        and not re.search(r"(?:^|;)\s*display\s*:\s*none\b", element.get("style", ""), re.IGNORECASE)
    )


class Website(models.Model):
    _inherit = "website"

    def _render_template(self, template: str | int, values: dict | None = None) -> Markup:
        rendered = super()._render_template(template, values)
        if "s_cover" not in rendered or not rendered.lstrip().startswith(("<!DOCTYPE html>", "<!doctype html>")):
            return rendered
        viewport = _VIEWPORT.search(rendered, endpos=rendered.find("</head>"))
        if not viewport:
            return rendered
        page = html.document_fromstring(rendered)
        if page.get("data-editable") or page.get("data-translatable"):
            return rendered
        url = _first_cover_image_url(page)
        if not url or url in page.xpath("./head/link[@rel='preload'][@as='image']/@href"):
            return rendered
        preload = Markup('<link rel="preload" as="image" fetchpriority="high" href="{}">').format(url)
        return rendered[: viewport.end()] + preload + rendered[viewport.end() :]


def _first_cover_image_url(page: html.HtmlElement) -> str | None:
    wraps = page.xpath("./body/div[@id='wrapwrap']/main/*[1][@id='wrap']")
    if not wraps:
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
