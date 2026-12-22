# Staff Guides

Install `staff_guides` to add **Knowledge → Staff Training**. The module
depends on OCA `document_page_approval`. The menu lists published guides
under the top-level categories the product opts in.

Keep the existing product category and page records and their external IDs.
Seed guides as `noupdate="1"` data. When adopting the addon, load new seeds
before enabling approval on their category so the initial versions are
published. Then set `staff_guides_category`, `approval_required`, and
`approver_gid` on the existing top-level category. Give the intended
approver direct membership in both the product-owned approver group and the
OCA **Approver** group so pending requests can notify them. OCA Knowledge
Managers can approve across categories.

Give readers the OCA Knowledge user group and proposers the Knowledge Editor
group. Proposers can edit and save a guide to send the body change to review.
To include a revision name and summary, create a draft in **Change Requests**
and choose **Send to Review**. To restore earlier text, copy it from History
into a new request and approve it. Both revisions stay in History.

A guide seeded later under a category that already requires approval starts
with a pending initial revision. Approve it from **Change Requests** to show
it in Staff Training.

For an approver editing a guide's body, **Save** sends it to review. Then
choose **Change Requests**, open the pending row and select **Approve**.
That adds three clicks. OCA has no automatic approval setting limited to the
approver's own edits in an approval-required category.

Approvers can create guides from the Knowledge page list by choosing a guide
category. Before approving, check the diff against the current page if more
than one revision is pending.
