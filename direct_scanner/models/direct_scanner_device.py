import re
from typing import TYPE_CHECKING

from markupsafe import Markup
from odoo import api, fields, models
from psycopg2 import IntegrityError, errorcodes

if TYPE_CHECKING:
    import odoo

DEVICE_SERIAL = re.compile(r"[A-Za-z0-9_-]{1,40}")
FIRMWARE_TEXT = re.compile(r"[ -~]{1,64}")
FIRMWARE_VERSION = re.compile(r"([A-Z]{2})([0-9]{6})([A-Z]{3})")
STATION_ID = re.compile(r"[0-9a-f-]{36}")
UPDATE_ACTIVITY = "direct_scanner.activity_scanner_firmware"
MAX_USB_PRODUCT_ID = 0xFFFF


def _firmware_status(version: str | None, minimum: str | None) -> str:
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
    _inherit = ("mail.thread", "mail.activity.mixin")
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
    def _record_reading(self, product_id: int, station: str, reading: dict) -> dict[str, str]:
        if (
            type(product_id) is not int
            or not 0 <= product_id <= MAX_USB_PRODUCT_ID
            or not isinstance(station, str)
            or not STATION_ID.fullmatch(station)
            or not isinstance(reading, dict)
        ):
            return {"status": "unknown"}
        serial = reading.get("serial")
        kind = reading.get("kind")
        if not isinstance(serial, str) or not DEVICE_SERIAL.fullmatch(serial) or kind not in ("base", "scanner"):
            return {"status": "unknown"}
        version = reading.get("version")
        if not isinstance(version, str) or not FIRMWARE_TEXT.fullmatch(version):
            version = None

        product = reading.get("product")
        if not isinstance(product, str) or not FIRMWARE_TEXT.fullmatch(product):
            product = ""

        company = self.env.company
        scanner_model = self._firmware_model(product_id, kind, product)
        if not scanner_model:
            return {"status": "unknown"}
        minimum = scanner_model.minimum_base_firmware if kind == "base" else scanner_model.minimum_scanner_firmware
        status = _firmware_status(version, minimum or None)
        result = {"status": status}
        if status == "outdated":
            result["minimum"] = minimum
        device = self.sudo().search([("serial", "=", serial)], limit=1)
        if device and (device.company_id not in self.env.user.company_ids or device.kind != kind):
            return result
        values = {
            "kind": kind,
            "model_id": scanner_model.id,
            "firmware": version,
            "last_seen": fields.Datetime.now(),
            "station": station[:13],
            "user_id": self.env.uid,
            "company_id": company.id,
        }
        if device:
            device.write(values)
        else:
            try:
                with self.env.cr.savepoint():
                    device = self.sudo().create({"serial": serial, **values})
            except IntegrityError as error:
                if (
                    error.pgcode != errorcodes.UNIQUE_VIOLATION
                    or error.diag.constraint_name != "direct_scanner_device_serial_unique"
                ):
                    raise
                return {"status": "retry"}

        device._update_firmware_activity(status)
        return result

    @api.model
    def _firmware_model(self, product_id: int, kind: str, product: str) -> "odoo.model.direct_scanner_model":
        company = self.env.company
        company_models = company.direct_scanner_model_id | company.direct_scanner_other_model_ids.sorted()
        matching_models = self.env["direct.scanner.model"].search(
            [
                ("usb_vendor_id", "=ilike", "0c2e"),
                ("supports_hid_pos", "=", True),
                "|",
                ("usb_product_id", "=ilike", f"{product_id:04x}"),
                ("usb_product_id", "=", False),
            ]
        )
        preferred = (company_models & matching_models) | matching_models
        exact = preferred.filtered("usb_product_id")[:1]
        if exact:
            return exact
        if kind == "base" or re.search(r"\b1472g\b", product, re.IGNORECASE):
            voyager = self.env.ref("direct_scanner.honeywell_voyager_1472g", raise_if_not_found=False)
            if voyager and voyager in preferred:
                return voyager
        if re.search(r"\b1470g\b", product, re.IGNORECASE):
            corded = preferred.filtered(lambda model: re.search(r"\b1470g\b", model.name, re.IGNORECASE))
            if len(corded) == 1:
                return corded
        return self.env["direct.scanner.model"]

    def _firmware_assignee_can_read(self, user: "odoo.model.res_users", role: "odoo.model.res_role") -> bool:
        if not user and not role.active:
            return False
        return any(
            member.active
            and not member.share
            and self.company_id in member.company_ids
            and self.with_user(member).with_context(allowed_company_ids=self.company_id.ids).has_access("read")
            for member in user or role.user_ids
        )

    def _firmware_activity_assignment(self, activity: "odoo.model.mail_activity") -> dict[str, int | bool] | None:
        if activity and self._firmware_assignee_can_read(activity.user_id, activity.role_id):
            return None
        activity_type = self.env.ref(UPDATE_ACTIVITY, raise_if_not_found=False)
        if not activity_type:
            return None
        user, role = activity_type.default_user_id, activity_type.default_role_id
        if self._firmware_assignee_can_read(user, role):
            return {"user_id": user.id, "role_id": role.id} if activity else {}
        managers = self.env.ref("base.group_system").all_user_ids.filtered(
            lambda manager: self._firmware_assignee_can_read(manager, self.env["res.role"])
        )
        fallback = managers.sorted(lambda manager: (not manager.login_date, manager.id))[:1]
        return {"user_id": fallback.id, "role_id": False} if fallback else None

    def _update_firmware_activity(self, status: str) -> None:
        self.ensure_one()
        activity = self.activity_search([UPDATE_ACTIVITY])
        if status in ("current", "no_minimum"):
            feedback = (
                self.env._("Odoo read firmware at or above the model minimum.")
                if status == "current"
                else self.env._("This scanner model has no firmware minimum.")
            )
            activity.action_feedback(feedback=feedback)
            return
        if status != "outdated" and not activity:
            return
        assignment = self._firmware_activity_assignment(activity)
        if assignment is None:
            return
        if activity:
            activity.write(assignment)
            return
        self.activity_schedule(
            UPDATE_ACTIVITY,
            summary=self.env._("Update scanner firmware with EZConfig"),
            note=Markup("<p>%s</p>")
            % self.env._(
                "On Windows, open Honeywell EZConfig. For the Voyager 1472g, scan the USB Serial setup code "
                "if EZConfig cannot see the device. Choose Update Firmware, select the correct firmware file, "
                "and wait for Flash Operation Complete. Update the scanner before the base if both need an update. "
                "Scan the USB HID Barcode Scanner setup code, reconnect in Odoo, and run Test scan."
            ),
            **assignment,
        )
