{
    "name": "House Standard",
    "version": "20.0.1.7.0",
    "summary": "Install the house backend look and defaults every product shares",
    "category": "Hidden",
    "author": "Chris Busillo (Shiny Computers)",
    "maintainers": ["cbusillo"],
    "license": "LGPL-3",
    "depends": ["auth_oauth", "auth_signup", "contacts", "document_page", "environment_banner", "muk_web_theme", "web_dark_mode"],
    "data": [
        "data/app_grid_action.xml",
        "data/contacts_action.xml",
        "data/house_defaults.xml",
        "data/login_defaults.xml",
        "views/res_users_views.xml",
    ],
    "assets": {
        "web._assets_primary_variables": [
            (
                "before",
                "muk_web_colors/static/src/colors/theme/theme.scss",
                "house_standard/static/src/scss/colors.scss",
            ),
            (
                "after",
                "muk_web_theme/static/src/colors/theme/theme.scss",
                "house_standard/static/src/scss/primary_variables.scss",
            ),
        ],
        "web.assets_backend": [
            "house_standard/static/src/app_grid/*",
            "house_standard/static/src/color_scheme.js",
            "house_standard/static/src/search/*",
            "house_standard/static/src/scss/house_standard.scss",
        ],
        "web.assets_unit_tests": ["house_standard/static/tests/color_scheme.test.js"],
        "web.assets_web_dark": [
            ("remove", "house_standard/static/src/scss/colors.scss"),
            ("remove", "house_standard/static/src/scss/primary_variables.scss"),
        ],
    },
    "post_init_hook": "apply_house_defaults",
    "installable": True,
    "application": False,
}
