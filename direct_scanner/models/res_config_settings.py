from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    direct_scanner_enabled = fields.Boolean("Direct Scanner", config_parameter="direct_scanner.enabled")
