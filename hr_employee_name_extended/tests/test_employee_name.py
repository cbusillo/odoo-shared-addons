from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import new_test_user

from .common_imports import common


@common.tagged(*common.UNIT_TAGS)
class TestEmployeeName(common.TransactionCase):
    # noinspection PyPep8Naming
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.Employee = cls.env["hr.employee"]
        cls.ICP = cls.env["ir.config_parameter"].sudo()

    def setUp(self) -> None:
        super().setUp()
        self.ICP.set_str("user_name_extended.format", "western")
        self.ICP.set_str("user_name_extended.custom_pattern", False)

    def test_create_and_defaults(self) -> None:
        emp = self.Employee.create({"first_name": "John", "last_name": "Doe"})
        self.assertEqual(emp.nick_name, "John")
        self.assertEqual(emp.name, "John Doe")
        self.assertEqual(emp.display_name, "John Doe")

    def test_part_write_updates_name_and_resource(self) -> None:
        emp = self.Employee.create({"first_name": "John", "last_name": "Doe"})
        self.assertEqual(emp.resource_id.name, emp.name)
        emp.write({"first_name": "Jack"})
        self.assertEqual(emp.name, "Jack Doe")
        self.assertEqual(emp.resource_id.name, "Jack Doe")

    def test_display_with_nickname(self) -> None:
        emp = self.Employee.create({"first_name": "William", "last_name": "Gates", "nick_name": "Bill"})
        self.assertEqual(emp.display_name, "Bill (William Gates)")

    def test_validation_spaces(self) -> None:
        with self.assertRaises(ValidationError):
            self.Employee.create({"first_name": "  John  ", "last_name": "Doe"})

    def test_name_search_filters_nickname_matches_by_domain(self) -> None:
        emp = self.Employee.create({"first_name": "Alice", "last_name": "Smith", "nick_name": "Ally"})
        self.assertEqual(
            self.Employee.name_search("Ally", domain=[("id", "=", emp.id)]),
            [(emp.id, emp.display_name)],
        )
        self.assertNotIn(
            (emp.id, emp.display_name),
            self.Employee.name_search("Ally", domain=[("id", "!=", emp.id)]),
        )

    def test_inverse_on_name_write(self) -> None:
        self.ICP.set_str("user_name_extended.format", "asian")
        emp = self.Employee.create({"first_name": "Wei", "last_name": "Zhang"})
        emp.name = "Li Wei"
        emp.invalidate_recordset(["first_name", "last_name", "name"])
        self.assertEqual(emp.first_name, "Wei")
        self.assertEqual(emp.last_name, "Li")
        self.assertEqual(emp.name, "Li Wei")

    def test_external_partner_user_changes_do_not_break(self) -> None:
        partner = self.env["res.partner"].create({"name": "Partner A"})
        user = self.env["res.users"].create({"name": "User A", "login": "u@example.com", "partner_id": partner.id})
        emp = self.Employee.create({"first_name": "Jane", "last_name": "Doe", "user_id": user.id, "work_contact_id": partner.id})
        partner.name = "Changed Partner"
        user.name = "Changed User"
        emp.invalidate_recordset(["first_name", "last_name", "name"])
        self.assertEqual(emp.first_name, "Jane")
        self.assertEqual(emp.last_name, "Doe")

    def test_opt_in_sync_via_context(self) -> None:
        partner = self.env["res.partner"].create({"name": "Partner B"})
        emp = self.Employee.create({"first_name": "Carl", "last_name": "Sagan", "work_contact_id": partner.id, "name_format": ""})
        partner.with_context(allow_employee_sync=True).write({"name": "Sagan Carl"})
        emp.invalidate_recordset(["first_name", "last_name", "name"])
        self.ICP.set_str("user_name_extended.format", "asian")
        partner.with_context(allow_employee_sync=True).write({"name": "Sagan Carl"})
        emp.invalidate_recordset(["first_name", "last_name", "name"])
        self.assertEqual(emp.first_name, "Carl")
        self.assertEqual(emp.last_name, "Sagan")

    def test_create_from_name_only_splits_parts(self) -> None:
        emp = self.Employee.create({"name": "Mary Major"})
        self.assertEqual((emp.first_name, emp.last_name, emp.nick_name), ("Mary", "Major", "Mary"))
        self.assertEqual(emp.name, "Mary Major")

    def test_create_from_name_only_respects_asian_format(self) -> None:
        self.ICP.set_str("user_name_extended.format", "asian")
        emp = self.Employee.create({"name": "Zhang Wei"})
        self.assertEqual((emp.first_name, emp.last_name), ("Wei", "Zhang"))

    def test_create_from_single_word_name(self) -> None:
        emp = self.Employee.create({"name": "Cher"})
        self.assertEqual(emp.first_name, "Cher")
        self.assertFalse(emp.last_name)

    def test_create_without_any_name_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            self.Employee.create({"name": "   "})

    def test_user_create_employee_action(self) -> None:
        user = self.env["res.users"].create({"name": "Pat Doe", "login": "pat.doe@example.com"})
        user.action_create_employee()
        self.assertEqual((user.employee_ids.first_name, user.employee_ids.last_name), ("Pat", "Doe"))

    def test_user_created_with_employee(self) -> None:
        user = self.env["res.users"].create({"name": "Sam Roe", "login": "sam.roe@example.com", "create_employee": True})
        self.assertEqual((user.employee_ids.first_name, user.employee_ids.last_name), ("Sam", "Roe"))

    def test_bulk_part_write_recomposes_each_name(self) -> None:
        employees = self.Employee.create([{"first_name": f"First{i}", "last_name": f"Last{i}"} for i in range(64)])

        employees.write({"last_name": "Bulk"})

        for index, employee in enumerate(employees):
            self.assertEqual(employee.name, f"First{index} Bulk")
            self.assertEqual(employee.resource_id.name, f"First{index} Bulk")

    def test_staff_without_hr_rights_can_read_employees_but_not_name_parts(self) -> None:
        emp = self.Employee.create({"first_name": "William", "last_name": "Gates", "nick_name": "Bill"})
        staff = new_test_user(self.env, login="name.staff", groups="base.group_user")
        self.env.invalidate_all()
        # Odoo's own flows, such as Calendar's work locations, search employees as staff.
        employee = self.Employee.with_user(staff).search([("id", "=", emp.id)])

        self.assertEqual((employee.name, employee.display_name), ("William Gates", "William Gates"))
        for name_part in ("first_name", "last_name", "nick_name", "name_format"):
            with self.subTest(name_part=name_part), self.assertRaises(AccessError):
                employee.read([name_part])

    def test_staff_without_hr_rights_pick_an_employee_by_name(self) -> None:
        emp = self.Employee.create({"first_name": "William", "last_name": "Gates", "nick_name": "Bill"})
        staff = new_test_user(self.env, login="name.staff", groups="base.group_user")
        employees = self.Employee.with_user(staff)

        self.assertEqual(employees.name_search("Gates", domain=[("id", "=", emp.id)]), [(emp.id, "William Gates")])
        self.assertFalse(employees.name_search("Bill", domain=[("id", "=", emp.id)]))
