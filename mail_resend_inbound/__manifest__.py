{
    "name": "Resend Inbound Mail",
    "version": "20.0.1.0.0",
    "category": "Discuss",
    "summary": "Hand mail received by Resend to Odoo's mail gateway",
    "author": "Shiny Computers",
    "maintainers": ["cbusillo"],
    "license": "LGPL-3",
    "depends": ["mail"],
    "data": [
        "security/ir.access.csv",
        "data/mail_activity_type.xml",
        "data/ir_cron.xml",
        "views/mail_resend_inbound_views.xml",
    ],
}
