{
    "name": "Environment Banner",
    "version": "20.0.0.4",
    "category": "Technical",
    "summary": "Show a non-production banner in the backend",
    "description": """
Display a backend banner for non-production environments.
    """,
    "author": "Shiny Computers",
    "maintainers": ["cbusillo"],
    "depends": [
        "web",
    ],
    "data": ["views/webclient_templates.xml", "views/review_templates.xml"],
    "assets": {
        "web.assets_backend": [
            "environment_banner/static/src/js/*.js",
            "environment_banner/static/src/xml/*.xml",
            "environment_banner/static/src/scss/*.scss",
        ],
    },
    "installable": True,
    "application": False,
    "license": "LGPL-3",
}
