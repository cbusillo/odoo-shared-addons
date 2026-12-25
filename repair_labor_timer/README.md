# Repair Labor Timer

Install this addon in an Odoo 20 workspace whose base image supplies OCA
Repair Timesheet. Link each mechanic's login to an employee in the repair's
company.

On a confirmed repair, tap **Start Work** and **Stop Work** in the header.
Each mechanic has a separate timer. The Labor tab shows the mechanic,
recorded time, and session status. Started At and Stopped At are available
from the column picker.

Sessions that cross midnight in the mechanic's time zone, run longer than
eight hours, or fail posting are held. A user with repair access and the
Timesheets Approver role can correct or discard a session on the repair.

Recorded work posts to the company's private Repair Labor project in Odoo
Timesheets. Payroll attendance uses its own records. Labor cost is visible
with Odoo HR access and stays blank if any posted entry has no cost.
