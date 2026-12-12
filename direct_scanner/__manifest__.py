{
    "name": "Direct Scanner",
    "version": "20.0.1.0.0",
    "summary": "Send scans straight to Odoo from a USB scanner in HID POS mode",
    "author": "Shiny Computers",
    "license": "LGPL-3",
    "depends": ["web", "base_setup"],
    "data": ["views/res_config_settings_views.xml"],
    "assets": {
        "web.assets_backend": [
            "direct_scanner/static/src/scan_report.js",
            "direct_scanner/static/src/direct_scanner_plugin.js",
            "direct_scanner/static/src/scanner_systray.js",
            "direct_scanner/static/src/scanner_systray.xml",
            "direct_scanner/static/src/direct_scanner.scss",
        ],
        "web.assets_unit_tests": ["direct_scanner/static/tests/**/*"],
    },
    "installable": True,
}
