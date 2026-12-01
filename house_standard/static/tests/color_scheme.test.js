import { defineMailModels } from "@mail/../tests/mail_test_helpers";
import { animationFrame, beforeEach, click, edit, expect, mockMatchMedia, test } from "@odoo/hoot";
import "@house_standard/color_scheme";
import {
    contains,
    defineModels,
    fields,
    mockService,
    models,
    mountView,
    patchWithCleanup,
} from "@web/../tests/web_test_helpers";
import { location } from "@web/core/browser/browser";
import { cookie } from "@web/core/browser/cookie";
import { _makeUser, user } from "@web/core/user";

class Contact extends models.Model {
    name = fields.Char();
    email = fields.Char();
    _records = [{ id: 1, name: "Contact", email: "original@example.test" }];
}
defineModels([Contact]);
defineMailModels();

beforeEach(() => {
    mockService("color_scheme", () => ({}));
    patchWithCleanup(user, _makeUser({ user_settings: { dark_mode_device_dependent: true } }));
    patchWithCleanup(location, {
        reload() {
            expect.step("reload");
        },
    });
    cookie.set("color_scheme", "light");
});

test("device appearance keeps an invalid draft and reloads a clean form", async () => {
    await mountView({
        type: "form",
        resModel: "contact",
        resId: 1,
        arch: `<form><field name="name" required="1"/><field name="email"/></form>`,
    });

    const email = "[name=email] input";
    await click(email);
    await edit("draft@example.test");
    mockMatchMedia({ "prefers-color-scheme": "dark" });
    await animationFrame();
    expect.verifySteps([]);
    expect(email).toHaveValue("draft@example.test");

    await click("[name=name] input");
    await edit("");
    await click(".o_form_button_save");
    await animationFrame();
    expect("[name=name]").toHaveClass("o_field_invalid");

    mockMatchMedia({ "prefers-color-scheme": "light" });
    await animationFrame();
    expect.verifySteps([]);
    expect(cookie.get("color_scheme")).toBe("light");
    expect("[name=name] input").toHaveValue("");
    expect(email).toHaveValue("draft@example.test");

    await click(".o_form_button_cancel");
    await animationFrame();
    mockMatchMedia({ "prefers-color-scheme": "dark" });
    await animationFrame();
    expect.verifySteps(["reload"]);
    expect(cookie.get("color_scheme")).toBe("dark");
});

test("device appearance keeps an inline edit", async () => {
    await mountView({
        type: "list",
        resModel: "contact",
        arch: `<list editable="bottom"><field name="name"/></list>`,
    });
    await contains(".o_data_cell").click();
    await contains(".o_data_cell input").edit("Draft name", { confirm: false });
    mockMatchMedia({ "prefers-color-scheme": "dark" });
    await animationFrame();
    expect.verifySteps([]);
    expect(".o_data_cell input").toHaveValue("Draft name");
});
