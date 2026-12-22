from odoo import api


def seed_base_firmware_minimum(env: api.Environment) -> None:
    model = env.ref("direct_scanner.honeywell_voyager_1472g", raise_if_not_found=False)
    if model and not model.minimum_base_firmware:
        model.minimum_base_firmware = "GK000506BAA"
