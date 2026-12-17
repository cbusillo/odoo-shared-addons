from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    direct_scanner_enabled = fields.Boolean("Direct Scanner", config_parameter="direct_scanner.enabled")
    direct_scanner_keeps_scans = fields.Boolean("Keep Every Scan", config_parameter="direct_scanner.keeps_scans")
    direct_scanner_model_id = fields.Many2one(related="company_id.direct_scanner_model_id", readonly=False)
    direct_scanner_other_model_ids = fields.Many2many(related="company_id.direct_scanner_other_model_ids", readonly=False)
