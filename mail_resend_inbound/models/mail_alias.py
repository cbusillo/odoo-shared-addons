from email.message import EmailMessage

from odoo import models


class MailAlias(models.Model):
    _inherit = "mail.alias"

    def _alias_bounce_incoming_email(self, message: EmailMessage, message_dict: dict, set_invalid: bool = True) -> None:
        if not self.env.context.get("mail_resend_inbound_handed_over_before"):
            super()._alias_bounce_incoming_email(message, message_dict, set_invalid=set_invalid)
