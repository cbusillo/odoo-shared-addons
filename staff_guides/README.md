# Staff Guides

Install `staff_guides` to add **Knowledge → Staff Training**. The module
depends on OCA `document_page_approval`. It lists content pages under the
categories the product opts in.

Keep the product's existing category and page records and their external IDs.
Seed new guides as `noupdate="1"` data. Load those seeds before enabling
approval on their category so the initial versions are published. After
loading the seeds, set `staff_guides_category`, `approval_required`, and
`approver_gid` on the existing category. Use a product-owned approver group.
Assign the intended approver to that group and the OCA **Approver** group.
OCA Knowledge Managers can approve across categories.

Give readers the OCA Knowledge user group and proposers the Knowledge Editor
group. Proposers open a guide, choose **Change Requests**, create and save a
draft, and choose **Send to Review**. Approvers can approve or cancel a pending
request. To restore earlier text, copy it from History into a new request and
approve it. This preserves both revisions.

An approver can approve their own saved draft directly. From an open guide,
the **Change Requests** path takes **Change Requests**, **New**, **Save**,
and **Approve**. A direct edit of an open guide normally takes **Save** after
editing. The approval path adds three clicks and skips **Send to Review** for
the approver. OCA has no setting for auto-approving an approver's own edit
while requiring approval for other editors in the same category.
