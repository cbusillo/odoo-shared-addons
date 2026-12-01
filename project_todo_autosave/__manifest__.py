{
    "name": "To-Do Description Autosave",
    "version": "20.0.1.0.0",
    "summary": "Save personal To-Do checklists and notes while editing",
    "category": "Productivity/To-Do",
    "author": "Chris Busillo (Shiny Computers)",
    "license": "LGPL-3",
    "depends": ["html_editor", "project_todo"],
    "auto_install": True,
    "data": ["views/project_task_views.xml"],
    "assets": {
        "web.assets_backend": ["project_todo_autosave/static/src/todo_form.js"],
    },
}
