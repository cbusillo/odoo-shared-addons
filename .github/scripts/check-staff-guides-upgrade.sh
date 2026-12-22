#!/usr/bin/env bash
set -euo pipefail

export PGHOST=database PGUSER=odoo PGDATABASE=staff_guides_upgrade
odoo=(--db_host="$PGHOST" --db_user="$PGUSER" --database="$PGDATABASE"
      --data-dir=/tmp/staff-guides-odoo --without-demo --no-http --workers=0 --max-cron-threads=0)

for _ in {1..30}; do
  if pg_isready --quiet --dbname=postgres; then
    break
  fi
  sleep 1
done
pg_isready --dbname=postgres

odoo-bin "${odoo[@]}" --stop-after-init --init=document_page
odoo-bin shell "${odoo[@]}" <<'PY'
import json
from pathlib import Path

from odoo.tools import convert_file

assert env["ir.module.module"].search([("name", "=", "document_page_approval")]).state == "uninstalled"
convert_file(env, "staff_guides", "tests/seed_guides.xml", {}, mode="init", noupdate=True)
page = env.ref("staff_guides.test_training_guide")
page.content = "<p>Existing owner edit</p>"
snapshot = {
    "page": page.id,
    "category": page.parent_id.id,
    "url": page.backend_url,
    "content": page.content,
    "history": sorted((revision.id, str(revision.content)) for revision in page.history_ids),
}
assert len(snapshot["history"]) == 2
Path("/tmp/staff-guides-before.json").write_text(json.dumps(snapshot))
env.cr.commit()
PY

odoo-bin "${odoo[@]}" --stop-after-init --init=staff_guides
odoo-bin shell "${odoo[@]}" <<'PY'
import json
from pathlib import Path

from odoo.tools import convert_file

category = env.ref("staff_guides.test_training_category")
category.write({
    "staff_guides_category": True,
    "approval_required": True,
    "approver_gid": env.ref("document_page_approval.group_document_approver_user").id,
})
convert_file(env, "staff_guides", "tests/seed_guides.xml", {}, mode="update", noupdate=True)
page = env.ref("staff_guides.test_training_guide")
expected = json.loads(Path("/tmp/staff-guides-before.json").read_text())
assert page.id == expected["page"]
assert page.parent_id.id == expected["category"]
assert page.backend_url == expected["url"]
assert page.content == expected["content"]
assert sorted([revision.id, str(revision.content)] for revision in page.history_ids) == expected["history"]
assert all(revision.state == "approved" for revision in page.history_ids)
assert page.is_approval_required
page.content = "<p>Published after adoption</p>"
proposal = env["document.page.history"].search([("page_id", "=", page.id), ("state", "=", "to approve")])
proposal.ensure_one()
proposal.action_approve()
assert page.content == "<p>Published after adoption</p>"
assert sorted([revision.id, str(revision.content)] for revision in page.history_ids - proposal) == expected["history"]
PY
printf 'Staff guides adoption preserved the existing page, URL, content and revision records.\n'
