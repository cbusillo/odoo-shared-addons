import { Component, onMounted, onWillDestroy, proxy, useListener, useOnChange } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { useDropdownState } from "@web/core/dropdown/dropdown_hooks";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { session } from "@web/session";
import { clearUncommittedChanges } from "@web/webclient/actions/action_plugin";
import { WebClient } from "@web/webclient/webclient";
import { PASS_KEY, reviewStorage, urlOnOrigin } from "./review_urls";

const { DateTime } = luxon;
const UNTIMED_STATUS_STAGES = new Set(["waiting", "going", "failed", "rejected", "late", "backup"]);
const REVIEW_ORIGIN = session.environment_banner?.review_origin;
const REQUEST_TIMEOUT = 4000;
const POLL_INTERVAL = 3000;
const LOCAL_TIME = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });
const LOCAL_DATE_TIME = new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
});

function decodeRelease(answer) {
    if (answer?.version !== 1) {
        return null;
    }
    const { stage, says, at, changes, review, accept, reject } = answer;
    if (stage === "ended") {
        return Object.keys(answer).length === 2 ? { stage } : null;
    }
    if (
        typeof stage !== "string" ||
        !stage.trim() ||
        typeof says !== "string" ||
        !says.trim() ||
        !Number.isSafeInteger(review) ||
        review < 0
    ) {
        return null;
    }
    const key = `environment_banner.review:${review}`;
    const ready = stage === "ready";
    const timed = stage === "scheduled" || stage === "live";
    if (!ready && !timed && !UNTIMED_STATUS_STAGES.has(stage)) {
        return { stage, says, key, changes: [] };
    }
    if (
        ready
            ? typeof accept !== "string" || typeof reject !== "string"
            : accept !== null || reject !== null
    ) {
        return null;
    }
    const time = timed && typeof at === "string" ? DateTime.fromISO(at, { setZone: true }) : null;
    if (timed ? !time?.isValid : at !== null) {
        return null;
    }
    if (
        !Array.isArray(changes) ||
        (!ready && changes.length) ||
        !changes.every(
            (change) =>
                typeof change?.text === "string" &&
                (change.path === null || typeof change.path === "string"),
        )
    ) {
        return null;
    }
    return {
        stage,
        says,
        time: time?.toMillis(),
        accept: urlOnOrigin(accept, REVIEW_ORIGIN, false),
        reject: urlOnOrigin(reject, REVIEW_ORIGIN, false),
        key,
        changes: changes.map(({ text, path }) => ({
            text,
            href: urlOnOrigin(path, window.location.origin),
        })),
    };
}

async function fetchRelease(pass, controller) {
    const timeout = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT);
    try {
        const response = await fetch(new URL("/client-bar", REVIEW_ORIGIN), {
            headers: { Authorization: `Bearer ${pass}` },
            credentials: "omit",
            redirect: "error",
            cache: "no-store",
            referrerPolicy: "no-referrer",
            signal: controller.signal,
        });
        return response.ok ? decodeRelease(await response.json()) : null;
    } catch {
        return null;
    } finally {
        window.clearTimeout(timeout);
    }
}

// Odoo changes the address just after it opens a screen or saves a new record.
function addressSettles() {
    return new Promise((resolve) => window.setTimeout(resolve));
}

class ClientReleaseBar extends Component {
    static template = "environment_banner.ClientReleaseBar";
    static components = { Dropdown };

    ui = useService("ui");
    menu = useDropdownState();
    state = proxy({ release: null });

    setup() {
        if (!REVIEW_ORIGIN) {
            return;
        }
        onMounted(() => void this.refresh());
        useListener(window, "focus", () => void this.refresh());
        useListener(window, "storage", (event) => {
            if (event.key === PASS_KEY || event.key === null) {
                this.state.release = null;
                void this.refresh();
            } else if (event.key === this.state.release?.key && event.newValue === "closed") {
                this.state.release = null;
            }
        });
        useListener(this.env.bus, "ACTION_MANAGER:UI-UPDATED", async () => {
            await addressSettles();
            if (this.release?.stage === "rejected" && window.location.pathname !== this.thankedOn) {
                this.state.release = null;
            }
        });
        onWillDestroy(() => {
            window.clearTimeout(this.timer);
            this.request?.abort();
            this.request = null;
        });
        useOnChange(
            () => [this.listed && this.release.key],
            (key) => {
                if (key && !reviewStorage(key) && this.seen !== key) {
                    this.seen = key;
                    reviewStorage(key, "seen");
                    this.menu.open();
                }
            },
        );
    }

    get release() {
        return this.state.release;
    }

    get listed() {
        const release = this.release;
        return (
            release?.stage === "ready" &&
            (release.changes.length > 1 || (release.changes.length === 1 && this.ui.isSmall))
        );
    }

    get count() {
        const length = this.state.release.changes.length;
        return length === 1 ? _t("1 change") : _t("%s changes", length);
    }

    get finished() {
        return ["live", "failed", "rejected"].includes(this.state.release?.stage);
    }

    get status() {
        const { says, time } = this.state.release;
        if (time === undefined) {
            return says;
        }
        const today = new Date(time).toDateString() === new Date().toDateString();
        return `${says} ${(today ? LOCAL_TIME : LOCAL_DATE_TIME).format(time)}`;
    }

    async refresh() {
        window.clearTimeout(this.timer);
        this.request?.abort();
        const pass = reviewStorage(PASS_KEY);
        if (this.pollingPass !== pass) {
            this.pollingPass = null;
        }
        if (!pass) {
            this.request = null;
            if (this.release?.stage !== "rejected") {
                this.state.release = null;
            }
            return;
        }
        const request = new AbortController();
        this.request = request;
        const release = await fetchRelease(pass, request);
        if (this.request !== request || pass !== reviewStorage(PASS_KEY)) {
            return;
        }
        this.request = null;
        if (release) {
            this.pollingPass = ["going", "backup"].includes(release.stage) ? pass : null;
        }
        if (release?.stage === "ended") {
            reviewStorage(PASS_KEY, null);
            this.state.release = null;
            return;
        }
        // The thanks for a Reject is said once: it stays on this page and shows on no other.
        if (release?.stage === "rejected") {
            reviewStorage(PASS_KEY, null);
            this.thankedOn = window.location.pathname;
        }
        if (this.state.release?.key !== release?.key) {
            this.menu.close();
        }
        this.state.release = release && reviewStorage(release.key) !== "closed" ? release : null;
        if (this.pollingPass === pass) {
            this.timer = window.setTimeout(() => void this.refresh(), POLL_INTERVAL);
        }
    }

    async openReview(action) {
        const release = this.release;
        if (!release?.accept || !release.reject || this.leaving) {
            return;
        }
        // As when leaving a form in Odoo: it saves first, and stays if it can't. A second press waits for that.
        this.leaving = true;
        const canLeave = await clearUncommittedChanges(this.env.bus).finally(() => (this.leaving = false));
        if (!canLeave) {
            return;
        }
        await addressSettles();
        const { pathname, search, hash } = window.location;
        const review = new URL(release[action]);
        review.searchParams.set("to", pathname + search + hash);
        window.location.assign(review.href);
    }

    close() {
        reviewStorage(this.state.release.key, "closed");
        this.state.release = null;
    }
}

patch(WebClient, { components: { ...WebClient.components, ClientReleaseBar } });
