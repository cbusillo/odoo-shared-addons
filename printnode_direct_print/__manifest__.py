{
    "name": "Personal Printer Routing",
    "version": "20.0.1.0.0",
    "author": "Shiny Computers",
    "license": "LGPL-3",
    "depends": ["web", "bus"],
    "external_dependencies": {"python": ["requests"]},
    "data": ["security/printer_groups.xml", "security/ir.access.csv", "views/printer_views.xml"],
    "assets": {
        "web.assets_backend": [
            ("after", "web/static/src/search/cog_menu/cog_menu.xml", "printnode_direct_print/static/src/print_menu.xml"),
            "printnode_direct_print/static/src/printing.js",
            "printnode_direct_print/static/src/print_menu.scss",
        ],
        "web.assets_unit_tests": ["printnode_direct_print/static/tests/printing.test.js"],
    },
    "installable": True,
}
