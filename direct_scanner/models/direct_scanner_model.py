from base64 import b64encode

from odoo import fields, models
from reportlab.graphics.barcode import createBarcodeDrawing

CODE_128_FNC3 = "\xf3"


class DirectScannerModel(models.Model):
    _name = "direct.scanner.model"
    _description = "Barcode scanner model"
    _order = "name"

    name = fields.Char(required=True)
    guide_url = fields.Char("Maker's Guide")
    setup_code_ids = fields.One2many("direct.scanner.setup.code", "model_id")

    def _setup_steps(self) -> dict:
        self.ensure_one()
        steps = {"direct": [], "keyboard": []}
        for code in self.setup_code_ids:
            steps[code.mode].append({"name": code.name, "image": code._image()})
        return {"id": self.id, "name": self.name, **steps}


class DirectScannerSetupCode(models.Model):
    _name = "direct.scanner.setup.code"
    _description = "Barcode scanner setup code"
    _order = "sequence, id"

    model_id = fields.Many2one("direct.scanner.model", required=True, ondelete="cascade", index=True)
    mode = fields.Selection([("direct", "Straight to Odoo"), ("keyboard", "Types like a keyboard")], required=True)
    sequence = fields.Integer()
    name = fields.Char(required=True, translate=True)
    value = fields.Char(required=True)

    def _image(self) -> str:
        self.ensure_one()
        barcode = createBarcodeDrawing("Code128", value=f"{CODE_128_FNC3}{self.value}", barWidth=2, barHeight=64, quiet=True)
        svg = barcode.asString("svg")
        return f"data:image/svg+xml;base64,{b64encode(svg.encode()).decode()}"
