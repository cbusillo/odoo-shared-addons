from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    direct_scanner_model_id = fields.Many2one("direct.scanner.model", "Primary Scanner")
    direct_scanner_other_model_ids = fields.Many2many("direct.scanner.model", string="Other Scanners")
