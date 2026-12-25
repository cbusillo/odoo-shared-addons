import re
from base64 import b64encode

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from reportlab.graphics.barcode import createBarcodeDrawing

CODE_128_FNC3 = "\xf3"
SETUP_BARCODE_PANEL_WIDTH = 288
USB_ID = re.compile(r"[0-9a-fA-F]{4}")


class DirectScannerModel(models.Model):
    _name = "direct.scanner.model"
    _description = "Barcode scanner model"
    _order = "sequence, name, id"

    sequence = fields.Integer(default=10)
    name = fields.Char(required=True)
    usb_vendor_id = fields.Char(
        "USB Vendor ID", help="Four hexadecimal digits, as the maker or the computer shows them, such as 0c2e."
    )
    usb_product_id = fields.Char(
        "USB Product ID",
        help="Four hexadecimal digits, as the scanner reports them in HID POS mode. "
        "Leave it empty to recognize every scanner from this maker.",
    )
    supports_hid_pos = fields.Boolean(
        "Can Send Scans Straight to Odoo",
        default=True,
        help="The scanner has a HID POS mode, also called USB HID Bar Code Scanner. Without it, the scanner types like a keyboard.",
    )
    minimum_base_firmware = fields.Char("Minimum Base Firmware")
    minimum_scanner_firmware = fields.Char("Minimum Scanner Firmware")
    guide_url = fields.Char("Maker's Guide")
    setup_code_ids = fields.One2many("direct.scanner.setup.code", "model_id", "Setup Codes")

    @api.constrains("usb_vendor_id", "usb_product_id")
    def _check_usb_ids(self) -> None:
        for scanner_model in self:
            for usb_id in (scanner_model.usb_vendor_id, scanner_model.usb_product_id):
                if usb_id and not USB_ID.fullmatch(usb_id):
                    raise ValidationError(self.env._("A USB ID has four hexadecimal digits, such as 0c2e. %s isn't one.", usb_id))
            if scanner_model.usb_product_id and not scanner_model.usb_vendor_id:
                raise ValidationError(self.env._("A USB product ID needs the maker's USB vendor ID."))

    def _setup_steps(self) -> dict:
        self.ensure_one()
        steps = {"direct": [], "keyboard": []}
        for code in self.setup_code_ids:
            steps[code.mode].append({"id": code.id, "name": code.name, "image": code._image()})
        return {
            "id": self.id,
            "name": self.name,
            "usb_vendor_id": _usb_number(self.usb_vendor_id or None),
            "usb_product_id": _usb_number(self.usb_product_id or None),
            "supports_hid_pos": self.supports_hid_pos,
            **steps,
        }


def _usb_number(usb_id: str | None) -> int | None:
    return int(usb_id, 16) if usb_id else None


class DirectScannerSetupCode(models.Model):
    _name = "direct.scanner.setup.code"
    _description = "Barcode scanner setup code"
    _order = "sequence, id"

    model_id = fields.Many2one("direct.scanner.model", required=True, ondelete="cascade", index=True)
    mode = fields.Selection([("direct", "Straight to Odoo"), ("keyboard", "Types like a keyboard")], required=True)
    sequence = fields.Integer()
    name = fields.Char(required=True, translate=True)
    value = fields.Char(required=True)
    fnc3_at_end = fields.Boolean("FNC3 After Barcode Value")

    def _image(self) -> str:
        self.ensure_one()
        value = f"{self.value}{CODE_128_FNC3}" if self.fnc3_at_end else f"{CODE_128_FNC3}{self.value}"
        barcode = createBarcodeDrawing("Code128", value=value, barWidth=2, barHeight=64, quiet=True)
        if barcode.width > SETUP_BARCODE_PANEL_WIDTH:
            barcode.scale(0.5, 1)
            barcode.width /= 2
        svg = barcode.asString("svg")
        return f"data:image/svg+xml;base64,{b64encode(svg.encode()).decode()}"
