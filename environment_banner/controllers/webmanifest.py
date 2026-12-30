from io import BytesIO
from math import hypot

from odoo import http
from odoo.addons.environment_banner.models.ir_http import PWA_ICON_PATH
from odoo.addons.web.controllers.webmanifest import WebManifest
from odoo.http import request
from PIL import Image, ImageOps

MASKABLE_SAFE_DIAMETER = 0.8
MEASURE_SIZE = (256, 256)
VISIBLE_ALPHA = 16
INVALID_LOGO_ERRORS = (OSError, Image.DecompressionBombError)


def _visible_diameter(logo: Image.Image) -> float:
    sample = ImageOps.contain(logo.getchannel("A"), MEASURE_SIZE)
    center_x, center_y = (sample.width - 1) / 2, (sample.height - 1) / 2
    radius = max(
        hypot(index % sample.width - center_x, index // sample.width - center_y)
        for index, alpha in enumerate(sample.tobytes())
        if alpha > VISIBLE_ALPHA
    )
    return 2 * (radius + 1) * logo.width / sample.width


def render_pwa_icon(logo: bytes, size: int) -> bytes:
    with Image.open(BytesIO(logo)) as source:
        logo_image = ImageOps.exif_transpose(source).convert("RGBA")
    visible = logo_image.getchannel("A").point(lambda alpha: 255 * (alpha > VISIBLE_ALPHA)).getbbox()
    icon = Image.new("RGB", (size, size), "white")
    if visible:
        logo_image = logo_image.crop(visible)
        scale = size * MASKABLE_SAFE_DIAMETER / _visible_diameter(logo_image)
        logo_image = ImageOps.scale(logo_image, scale)
        offset = ((size - logo_image.width) // 2, (size - logo_image.height) // 2)
        icon.paste(logo_image, offset, logo_image)
    with BytesIO() as output:
        icon.save(output, format="PNG")
        return output.getvalue()


class EnvironmentWebManifest(WebManifest):
    def _get_webmanifest(self) -> dict:
        manifest = super()._get_webmanifest()
        ir_http = request.env["ir.http"]
        manifest["name"] = ir_http._pwa_name(manifest["name"])
        if ir_http._pwa_has_company_icon():
            for icon in manifest["icons"]:
                size = icon["sizes"]
                if size in ("192x192", "512x512"):
                    icon["src"] = f"{PWA_ICON_PATH}/{size.partition('x')[0]}"
                    icon["purpose"] = "any maskable"
        return manifest

    @http.route(f"{PWA_ICON_PATH}/<int:size>", type="http", auth="public", methods=["GET"], readonly=True)
    def pwa_company_icon(self, size: int) -> http.Response:
        if size not in (180, 192, 512):
            raise request.not_found()
        ir_http = request.env["ir.http"]
        if ir_http._pwa_has_company_icon():
            try:
                icon = render_pwa_icon(ir_http._pwa_company().logo.content, size)
            except INVALID_LOGO_ERRORS:
                return request.redirect(f"/{self._icon_path()}", code=302)
            return http.Response(icon, content_type="image/png", headers={"Cache-Control": "no-cache"})
        return request.redirect(f"/{self._icon_path()}", code=302)
