import re

from markupsafe import Markup
from odoo import api, fields, models
from psycopg2.errors import UniqueViolation

DEVICE_SERIAL = re.compile(r"[A-Za-z0-9_-]{1,40}")
FIRMWARE_TEXT = re.compile(r"[ -~]{1,64}")
FIRMWARE_VERSION = re.compile(r"([A-Z]{2})([0-9]{6})([A-Z]{3})")
STATION_ID = re.compile(r"[0-9a-f-]{36}")
UPDATE_ACTIVITY = "direct_scanner.activity_scanner_firmware"
HONEYWELL_BASE_PRODUCT = 0x1193


def _firmware_status(version: str | bool, minimum: str | bool) -> str:
    if not version:
        return "unknown"
    if not minimum:
        return "no_minimum"
    detected = FIRMWARE_VERSION.fullmatch(version)
    required = FIRMWARE_VERSION.fullmatch(minimum)
    if not detected or not required or detected[1] != required[1]:
        return "unknown"
    return "outdated" if detected.groups()[1:] < required.groups()[1:] else "current"


class DirectScannerDevice(models.Model):
    _name = "direct.scanner.device"
    _description = "Barcode scanner device"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _rec_name = "serial"
    _mail_post_access = "read"
    _order = "last_seen desc, id"

    serial = fields.Char("Serial Number", required=True, readonly=True)
    kind = fields.Selection([("base", "Base"), ("scanner", "Scanner")], required=True, readonly=True)
    model_id = fields.Many2one("direct.scanner.model", required=True, ondelete="restrict", readonly=True)
    firmware = fields.Char(readonly=True)
    last_seen = fields.Datetime(required=True, readonly=True)
    station = fields.Char("Browser Station", required=True, readonly=True)
    user_id = fields.Many2one("res.users", "Last Seen By", readonly=True)
    company_id = fields.Many2one("res.company", required=True, index=True, readonly=True)

    _serial_unique = models.Constraint("unique (serial)", "A scanner serial number can only be recorded once.")

    @api.model
    def _record_reading(self, product_id: int, station: str, reading: dict) -> str:
        if (
            type(product_id) is not int
            or not 0 <= product_id <= 0xFFFF
            or not isinstance(station, str)
            or not STATION_ID.fullmatch(station)
            or not isinstance(reading, dict)
        ):
            return "unknown"
        serial = reading.get("serial")
        kind = reading.get("kind")
        if (
            not isinstance(serial, str)
            or not DEVICE_SERIAL.fullmatch(serial)
            or kind not in ("base", "scanner")
            or (kind == "base" and product_id != HONEYWELL_BASE_PRODUCT)
        ):
            return "unknown"
        version = reading.get("version")
        if not isinstance(version, str) or not FIRMWARE_TEXT.fullmatch(version):
            version = False

        scanner_model = self.env["direct.scanner.model"].search(
            [
                ("usb_vendor_id", "=ilike", "0c2e"),
                ("usb_product_id", "=ilike", f"{product_id:04x}"),
                ("supports_hid_pos", "=", True),
            ],
            limit=1,
        ) or self.env.ref("direct_scanner.honeywell_voyager_1472g")
        company = self.env.company
        device = self.sudo().search([("serial", "=", serial)], limit=1)
        if device and (device.company_id not in self.env.companies or device.kind != kind):
            return "unknown"
        values = {
            "kind": kind,
            "model_id": scanner_model.id,
            "firmware": version,
            "last_seen": fields.Datetime.now(),
            "station": station,
            "user_id": self.env.uid,
            "company_id": company.id,
        }
        if device:
            device.write(values)
        else:
            try:
                with self.env.cr.savepoint():
                    device = self.sudo().create({"serial": serial, **values})
            except UniqueViolation as error:
                if error.diag.constraint_name != "direct_scanner_device_serial_unique":
                    raise
                return "retry"

        minimum = scanner_model.minimum_base_firmware if kind == "base" else scanner_model.minimum_scanner_firmware
        status = _firmware_status(version, minimum)
        device._update_firmware_activity(status)
        return status

    def _update_firmware_activity(self, status: str) -> None:
        self.ensure_one()
        activity = self.activity_search([UPDATE_ACTIVITY])
        if status == "current":
            activity.action_feedback(feedback=self.env._("Odoo read firmware at or above the model minimum."))
        if status != "outdated" or activity:
            return
        managers = self.env.ref("base.group_system").all_user_ids.filtered(
            lambda user: user.active and not user.share and self.company_id in user.company_ids
        )
        if managers:
            self.activity_schedule(
                UPDATE_ACTIVITY,
                user_id=managers.sorted("id")[0].id,
                summary=self.env._("Update scanner firmware with EZConfig"),
                note=Markup("<p>%s</p>")
                % self.env._(
                    "On Windows, open Honeywell EZConfig. For the Voyager 1472g, scan the USB Serial setup code "
                    "if EZConfig cannot see the device. Choose Update Firmware, select the correct firmware file, "
                    "and wait for Flash Operation Complete. Update the scanner before the base if both need an update. "
                    "Scan the USB HID Barcode Scanner setup code, reconnect in Odoo, and run Test scan."
                ),
            )
