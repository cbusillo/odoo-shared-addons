import "@web/webclient/menus/menu_providers";
import { onWillDestroy } from "@odoo/owl";
import { CommandPalette } from "@web/core/commands/command_palette";
import { _t } from "@web/core/l10n/translation";
import { rpc } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { fuzzyLookup } from "@web/core/utils/search";
import { session } from "@web/session";

const providers = registry.category("command_provider");
const setup = registry.category("command_setup");
const RECORD_RESULTS = "house_record_results";
const DEBOUNCE_DELAY = 150;
const kinds = session.house_record_search_kinds || [];
const searches = new WeakMap();

function openRecords(action, result, id) {
    action.doAction({
        type: "ir.actions.act_window",
        name: result.label,
        res_model: result.model,
        res_id: id,
        views: id
            ? [[false, "form"]]
            : [
                  [false, "list"],
                  [false, "form"],
              ],
    });
}

function recordGroups(results) {
    const groups = [];
    for (const [kind, result, action] of [...results].sort(
        (a, b) => a[1].sequence - b[1].sequence,
    )) {
        const hits = [[], [], [], []];
        for (const hit of result.hits) {
            const rank = (hit.status ? 2 : 0) + (hit.exact ? 0 : 1);
            hits[rank].push({
                name: hit.status
                    ? _t("%(name)s · %(status)s", { name: hit.name, status: hit.status })
                    : hit.name,
                action: () => openRecords(action, result, hit.id),
                className: "o_house_record_hit",
                recordKey: `${kind}:${hit.id}`,
            });
        }
        hits.findLast((commands) => commands.length).push({
            name: _t("Show all %(kind)s", { kind: result.label }),
            action: () => openRecords(action, result),
            recordKey: kind,
        });
        hits.forEach((commands, rank) => {
            if (commands.length) {
                const category = `house_record_${kind}_${rank}`;
                groups.push({
                    category,
                    rank,
                    label: result.label,
                    commands: commands.map((command) => ({ ...command, category })),
                });
            }
        });
    }
    return groups.sort((a, b) => a.rank - b.rank);
}

const menu = providers.get("menu");

function findMenus(options) {
    return options.searchValue ? menu.provide(options) : [];
}

function matchCommands(provide) {
    return async (options) => {
        const commands = await provide(options);
        return options.searchValue
            ? fuzzyLookup(options.searchValue, commands, (command) => command.name)
            : commands;
    };
}

if (kinds.length) {
    setup.add(
        "default",
        {
            ...setup.get("default"),
            placeholder: _t("Search records or menus…"),
            debounceDelay: DEBOUNCE_DELAY,
        },
        { force: true },
    );
    providers.add("house_record_search", {
        providePreview: findMenus,
        provide(options) {
            const action = useService("action");
            const term = options.searchValue.trim();
            if (term.length >= 3 && options.publish) {
                const companyIds = user.context.allowed_company_ids;
                for (const kind of kinds) {
                    rpc(
                        "/house_record_search/find",
                        { kind, term, company_ids: companyIds },
                        { silent: true },
                    ).then(
                        (result) => options.publish(kind, result, action),
                        () => options.publish(kind, null, action),
                    );
                }
            }
            return [...(options.recordCommands || []), ...findMenus(options)];
        },
    });
}

function selectionKey(command) {
    return (
        command &&
        (command.recordKey || JSON.stringify([command.category, command.name, command.href]))
    );
}

function rememberSelection(palette) {
    const search = searches.get(palette);
    if (search) {
        search.selection = selectionKey(palette.state.selectedCommand);
    }
}

patch(CommandPalette.prototype, {
    setup() {
        super.setup();
        onWillDestroy(() => {
            searches.delete(this);
        });
    },

    selectCommandAndScrollTo(direction) {
        super.selectCommandAndScrollTo(direction);
        rememberSelection(this);
    },

    onCommandMouseEnter(index) {
        const previous = this.state.selectedCommand;
        super.onCommandMouseEnter(index);
        if (previous !== this.state.selectedCommand) {
            rememberSelection(this);
        }
    },

    setCommands(namespace, options) {
        const provider = kinds.length && providers.get("house_record_search");
        const previous = searches.get(this);
        searches.delete(this);
        this.state.recordSearchPending = false;
        this.state.recordSearchFailed = false;
        if (namespace !== "default" || !this.providersByNamespace.default.includes(provider)) {
            return super.setCommands(namespace, options);
        }

        const search = {
            term: options.searchValue,
            selection: previous?.term === options.searchValue ? previous.selection : null,
            results: [],
            remaining: kinds.length,
        };
        searches.set(this, search);
        this.state.recordSearchPending = !options.preview && options.searchValue.trim().length >= 3;
        this.providersByNamespace[RECORD_RESULTS] = this.providersByNamespace.default.map(
            (source) => {
                if (source === provider) {
                    return source;
                }
                return {
                    provide: matchCommands(source.provide.bind(source)),
                    providePreview:
                        source.providePreview && matchCommands(source.providePreview.bind(source)),
                };
            },
        );
        const base = this.configByNamespace.default || {};
        const categoryNames = { ...base.categoryNames, apps: _t("Apps"), menu_items: _t("Menus") };
        const categories = [...new Set([...(base.categories || []), "apps", "menu_items"])];
        this.configByNamespace[RECORD_RESULTS] = { ...base, categories, categoryNames };
        const render = async (additionalOptions) => {
            await super.setCommands(RECORD_RESULTS, { ...options, ...additionalOptions });
            if (searches.get(this) === search && search.selection) {
                const index = this.state.commands.findIndex(
                    (command) => selectionKey(command) === search.selection,
                );
                if (index >= 0) {
                    this.selectCommand(index);
                }
            }
        };
        const publish = async (key, result, action) => {
            await initial;
            if (
                searches.get(this) !== search ||
                this.state.namespace !== "default" ||
                this.state.searchValue !== options.searchValue
            ) {
                return;
            }
            this.state.recordSearchPending = --search.remaining > 0;
            if (result === null) {
                this.state.recordSearchFailed = true;
            }
            if (!result?.hits?.length) {
                return;
            }
            search.results.push([key, result, action]);
            const groups = recordGroups(search.results);
            this.configByNamespace[RECORD_RESULTS] = {
                ...base,
                categories: [...groups.map((group) => group.category), ...categories],
                categoryNames: {
                    ...categoryNames,
                    ...Object.fromEntries(groups.map(({ category, label }) => [category, label])),
                },
            };
            await render({ recordCommands: groups.flatMap((group) => group.commands) });
        };
        const initial = render({ publish });
        return initial;
    },
});
