{
    "name": "Repair Labor Timer",
    "version": "20.0.1.0.0",
    "category": "Inventory/Repair",
    "author": "Shiny Computers",
    "license": "AGPL-3",
    "depends": ["repair_timesheet"],
    "data": [
        "security/ir.access.csv",
        "wizard/repair_labor_correction_views.xml",
        "views/repair_order_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "repair_labor_timer/static/src/repair_timer.js",
            "repair_labor_timer/static/src/repair_timer.xml",
        ],
    },
}
