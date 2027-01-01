import "@web/webclient/menus/menu_providers";
import * as BarcodeScanner from "@web/core/barcode/barcode_dialog";
import { isBarcodeScannerSupported } from "@web/core/barcode/barcode_video_scanner";
import { isMobileOS } from "@web/core/browser/feature_detection";
import { Component, onWillDestroy, t, useOnChange, useProps } from "@odoo/owl";
import { CommandPalette, defaultCommandItemProps } from "@web/core/commands/command_palette";
import { Dialog } from "@web/core/dialog/dialog";
import { Domain } from "@web/core/domain";
import { _t } from "@web/core/l10n/translation";
import { rpc } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useAutofocus, useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { fuzzyLookup } from "@web/core/utils/search";
import { session } from "@web/session";

const providers = registry.category("command_provider");
const setup = registry.category("command_setup");
const RECORD_RESULTS = "house_record_results";
const DEBOUNCE_DELAY = 150;
const SHOW_ALL_CLASS = "o_house_record_show_all";
const labels = session.house_record_search_kinds || {};
const kinds = Object.keys(labels);
const MAX_PLACEHOLDER_KINDS = 3;
export const searchPlaceholder = kinds.length
    ? _t("Search %(kinds)s…", {
          kinds: new Intl.ListFormat(user.lang, { type: "unit", style: "short" }).format(
              kinds.slice(0, MAX_PLACEHOLDER_KINDS).map((kind) => String(labels[kind])),
          ),
      })
    : _t("Search menus…");
const searches = new WeakMap();

export class RecordCommandItem extends Component {
    static template = "house_record_search.RecordCommandItem";
    props = useProps({
        ...defaultCommandItemProps,
        detail: t.string(),
        status: t.string(),
        kindIcon: t.string(),
    });
}

export class RecordScanButton extends Component {
    static template = "house_record_search.RecordScanButton";
    props = useProps({ onScan: t.function() });

    get isAvailable() {
        return isMobileOS() && isBarcodeScannerSupported();
    }

    async scan() {
        const code = (await BarcodeScanner.scanBarcode(this.env))?.trim();
        if (code) {
            this.props.onScan(code);
        }
    }
}

function alignPalette(root) {
    const panel = root.closest(".o_command_palette");
    panel.classList.add("o_house_record_palette");
    const page = document.querySelector(".o_web_client > .o_action_manager");
    const sidebar = document.getElementById("mk_apps_sidebar");
    if (!page || !sidebar) {
        return;
    }
    const align = () => {
        const { left, right } = page.getBoundingClientRect();
        const offset = sidebar.offsetWidth ? (left + right - window.innerWidth) / 2 : 0;
        const trigger = page.querySelector(".o_house_record_search input");
        const top = offset && trigger?.getBoundingClientRect().top;
        panel.style.translate = offset ? `${offset}px 0` : "";
        panel.style.top = top > 0 ? `${top}px` : "";
    };
    align();
    const observer = new ResizeObserver(align);
    observer.observe(page);
    observer.observe(sidebar);
    return observer;
}

export function isRecordQuery(term) {
    return kinds.length > 0 && term?.trim().length >= 3 && !/^[\/@#]/.test(term);
}

async function openRecords({ action, orm }, result, { id, term }) {
    if (id) {
        action.doAction(await orm.call(result.model, "get_record_default_action", [[id]]));
        return;
    }
    const { list_action: listAction, list_filter: listFilter, scope } = result;
    const filtered = listFilter.length > 0;
    const options = filtered
        ? {
              props: {
                  activateFavorite: false,
                  dynamicFilters: [{ description: term.trim(), domain: listFilter }],
              },
          }
        : {};
    if (listAction) {
        const list = await action.loadAction(listAction);
        await action.doAction({
            ...list,
            views: list.views.filter(([, type]) => type !== "search"),
            domain: Domain.and([list.domain, scope]).toList({}),
        }, options);
        return;
    }
    action.doAction({
        type: "ir.actions.act_window",
        name: result.label,
        res_model: result.model,
        views: [
            [false, "list"],
            [false, "form"],
        ],
        domain: scope,
        context: term && !filtered ? { search_default_name: term } : {},
    }, options);
}

function rankOf(hit) {
    return (hit.status ? 2 : 0) + (hit.exact ? 0 : 1);
}

function recordGroups(results, term) {
    return [...results]
        .map(([kind, result, services]) => {
            const category = `house_record_${kind}`;
            const hits = result.hits;
            const records = hits.map((hit) => ({
                name: hit.name,
                Component: RecordCommandItem,
                props: { detail: hit.detail, status: hit.status, kindIcon: result.icon },
                action: () => openRecords(services, result, { id: hit.id }),
                className: result.has_title_fields
                    ? "o_house_record_hit o_house_record_composed_title"
                    : "o_house_record_hit",
                recordKey: `${kind}:${hit.id}`,
                category,
            }));
            const showAll = {
                name: _t("Show all"),
                action: () => openRecords(services, result, { term }),
                className: SHOW_ALL_CLASS,
                recordKey: kind,
                category,
            };
            return {
                category,
                label: result.label,
                rank: Math.min(...hits.map(rankOf)),
                sequence: result.sequence,
                priority: result.priority,
                commands: [showAll, ...records],
            };
        })
        .sort((a, b) => a.priority - b.priority || a.rank - b.rank || a.sequence - b.sequence);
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
            emptyMessage: _t("No records or menus found"),
            placeholder: searchPlaceholder,
            debounceDelay: DEBOUNCE_DELAY,
        },
        { force: true },
    );
    providers.add("house_record_search", {
        providePreview: findMenus,
        provide(options) {
            const services = { action: useService("action"), orm: useService("orm") };
            const term = options.searchValue.trim();
            if (term.length >= 3 && options.publish) {
                const companyIds = user.context.allowed_company_ids;
                for (const kind of kinds) {
                    rpc(
                        "/house_record_search/find",
                        { kind, term, company_ids: companyIds },
                        { silent: true },
                    ).then(
                        (result) => options.publish(kind, result, services),
                        () => options.publish(kind, null, services),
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
    palette.houseSearch.enter = null;
    const search = searches.get(palette);
    if (search) {
        search.selection = selectionKey(palette.state.selectedCommand);
    }
}

class CommandPaletteDialog extends Dialog {
    setup() {
        super.setup();
        this.bodyTabIndex = undefined;
    }
}

patch(CommandPalette, {
    components: { ...CommandPalette.components, Dialog: CommandPaletteDialog, RecordScanButton },
});

patch(CommandPalette.prototype, {
    setup() {
        super.setup();
        const homeSearch = this.props.config.houseHomeSearch;
        this.houseSearch = homeSearch || { enter: this.props.config.houseScan };
        if (homeSearch) {
            useAutofocus({ ref: this.inputRef, mobile: true });
            useOnChange(
                () => [this.inputRef()],
                (input) => {
                    homeSearch.queueEnter = input ? (event) => this.queueEnter(event) : null;
                    const { source } = homeSearch;
                    if (input && source) {
                        if (input.value !== source.value) {
                            input.value = source.value;
                            this.debounceSearch(input.value);
                        }
                        homeSearch.source = null;
                        source.value = "";
                        source.inert = homeSearch.touch;
                    }
                },
            );
        }
        let observer;
        useOnChange(
            () => [this.root()],
            (root) => {
                observer?.disconnect();
                if (
                    root &&
                    this.props.config.providers.includes(providers.get("house_record_search", null))
                ) {
                    observer = alignPalette(root);
                }
            },
        );
        onWillDestroy(() => {
            if (homeSearch) {
                setTimeout(() => (homeSearch.input.inert = false));
            }
            observer?.disconnect();
            searches.delete(this);
        });
    },

    get isRecordSearch() {
        return this.providersByNamespace.default.includes(providers.get("house_record_search", null));
    },

    onScan(code) {
        const input = this.inputRef();
        if (input) {
            input.value = code;
            input.dispatchEvent(new Event("input"));
            this.houseSearch.enter = code;
        }
    },

    queueEnter(event) {
        const term = this.houseSearch.source?.value ?? this.inputRef()?.value;
        const search = searches.get(this);
        if (
            event.key === "Enter" &&
            !event.altKey &&
            !event.shiftKey &&
            !event.isComposing &&
            this.state.namespace === "default" &&
            this.providersByNamespace.default.includes(providers.get("house_record_search", null)) &&
            isRecordQuery(term) &&
            (this.state.isLoading || this.state.recordSearchPending || search?.term !== term || search?.preview)
        ) {
            const selected = search?.term === term && search?.selection;
            this.houseSearch.enter = event.ctrlKey || event.metaKey || selected ? null : term;
            event.preventDefault();
            event.stopPropagation();
            return true;
        }
        return false;
    },

    onKeyDown(event) {
        if (this.queueEnter(event)) {
            return;
        }
        if (event.key === "Escape") {
            this.houseSearch.enter = null;
        }
        return super.onKeyDown(event);
    },

    onSearchInput(event) {
        this.houseSearch.enter = null;
        return super.onSearchInput(event);
    },

    onWindowMouseDown(event) {
        if (this.root()?.closest(".o_inactive_modal")) {
            return;
        }
        this.houseSearch.enter = null;
        return super.onWindowMouseDown(event);
    },

    onCommandClicked(event, index) {
        this.houseSearch.enter = null;
        return super.onCommandClicked(event, index);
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
            preview: options.preview,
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
            if (searches.get(this) !== search) {
                return;
            }
            const { commands } = this.state;
            const selected =
                commands.find((command) => selectionKey(command) === search.selection) ||
                commands.find((command) => command.className !== SHOW_ALL_CLASS);
            if (selected) {
                this.selectCommand(commands.indexOf(selected));
            }
        };
        const isCurrent = () =>
            searches.get(this) === search &&
            this.state.namespace === "default" &&
            this.state.searchValue === options.searchValue;
        const publish = async (key, result, services) => {
            await initial;
            if (!isCurrent()) {
                return;
            }
            if (!Array.isArray(result?.hits)) {
                this.state.recordSearchFailed = true;
            }
            if (result?.hits?.length) {
                search.results.push([key, result, services]);
                const groups = recordGroups(search.results, search.term.trim());
                this.configByNamespace[RECORD_RESULTS] = {
                    ...base,
                    categories: [...groups.map((group) => group.category), ...categories],
                    categoryNames: {
                        ...categoryNames,
                        ...Object.fromEntries(groups.map(({ category, label }) => [category, label])),
                    },
                };
                search.rendered = render({ recordCommands: groups.flatMap((group) => group.commands) });
            }
            if (--search.remaining) {
                return;
            }
            await search.rendered;
            if (!isCurrent()) {
                return;
            }
            this.state.recordSearchPending = false;
            if (this.houseSearch.enter === search.term) {
                this.houseSearch.enter = null;
                const exact = search.results.flatMap(([, result, services]) =>
                    result.hits.filter((hit) => hit.exact).map(({ id }) =>
                        () => openRecords(services, result, { id })
                    )
                );
                if (!this.state.recordSearchFailed && exact.length === 1) {
                    this.executeCommand({ action: exact[0] });
                }
            }
        };
        const initial = render({ publish });
        return initial;
    },
});
