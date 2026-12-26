import { Component, onMounted, onWillDestroy, proxy, useEffect, useExternalListener } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { useDropdownState } from "@web/core/dropdown/dropdown_hooks";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { session } from "@web/session";
import { WebClient } from "@web/webclient/webclient";
import { PASS_KEY, reviewStorage, urlOnOrigin } from "./review_urls";

const { DateTime } = luxon;
const REVIEW_ORIGIN = session.environment_banner?.review_origin;
const REQUEST_TIMEOUT = 4000;
const GOING_INTERVAL = 3000;
const STAGES = new Set(["ready", "scheduled", "waiting", "going", "live", "failed"]);

function decodeRelease(answer) {
    if (answer?.version !== 1) {
        return null;
    }
    const { stage, says, at, changes, window: reviewWindow } = answer;
    if (stage === "ended" && Object.keys(answer).length === 2) {
        return { stage };
    }
    if (!STAGES.has(stage) || typeof says !== "string" || !says || typeof reviewWindow !== "string") {
        return null;
    }
    const timed = stage === "scheduled" || stage === "live";
    const time = timed && typeof at === "string" ? DateTime.fromISO(at, { setZone: true }) : null;
    if (timed ? !time?.isValid : at !== null) {
        return null;
    }
    if (!Array.isArray(changes) || (stage !== "ready" && changes.length) ||
        !changes.every((change) => typeof change?.text === "string" &&
            (change.path === null || typeof change.path === "string"))) {
        return null;
    }
    const href = urlOnOrigin(reviewWindow, REVIEW_ORIGIN, false);
    return {
        stage, says, time, href,
        key: `environment_banner.review:${href || reviewWindow}`,
        changes: changes.map(({ text, path }) => ({ text, href: urlOnOrigin(path, window.location.origin) })),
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

class ClientReleaseBar extends Component {
    static template = "environment_banner.ClientReleaseBar";
    static components = { Dropdown };
    static props = {};

    setup() {
        this.ui = useService("ui");
        this.menu = useDropdownState();
        this.state = proxy({ release: null });
        if (!REVIEW_ORIGIN) {
            return;
        }
        onMounted(() => this.refresh());
        useExternalListener(window, "focus", () => this.refresh());
        useExternalListener(window, "storage", (event) => {
            if (event.key === PASS_KEY || event.key === null) {
                this.state.release = null;
                this.refresh();
            } else if (event.key === this.state.release?.key && event.newValue === "closed") {
                this.state.release = null;
            }
        });
        onWillDestroy(() => {
            window.clearTimeout(this.timer);
            this.request?.abort();
            this.request = null;
        });
        useEffect((key) => {
            if (key && !reviewStorage(key) && this.seen !== key) {
                this.seen = key;
                reviewStorage(key, "seen");
                this.menu.open();
            }
        }, () => [this.listed && this.state.release.key]);
    }

    get listed() {
        const release = this.state.release;
        return release?.stage === "ready" &&
            (release.changes.length > 1 || (release.changes.length === 1 && this.ui.isSmall));
    }

    get count() {
        const length = this.state.release.changes.length;
        return length === 1 ? _t("1 change") : _t("%s changes", length);
    }

    get finished() {
        return ["live", "failed"].includes(this.state.release?.stage);
    }

    get status() {
        const { says, time } = this.state.release;
        return time ? `${says} ${time.toLocal().toLocaleString(DateTime.TIME_SIMPLE)}` : says;
    }

    async refresh() {
        window.clearTimeout(this.timer);
        this.request?.abort();
        const pass = reviewStorage(PASS_KEY);
        if (!pass) {
            this.request = null;
            this.state.release = null;
            return;
        }
        const request = new AbortController();
        this.request = request;
        const release = await fetchRelease(pass, request);
        if (this.request !== request || pass !== reviewStorage(PASS_KEY)) {
            return;
        }
        this.request = null;
        if (release?.stage === "ended") {
            reviewStorage(PASS_KEY, null);
            this.state.release = null;
            return;
        }
        if (this.state.release?.key !== release?.key) {
            this.menu.close();
        }
        this.state.release = release && reviewStorage(release.key) !== "closed" ? release : null;
        if (release?.stage === "going") {
            this.timer = window.setTimeout(() => this.refresh(), GOING_INTERVAL);
        }
    }

    openReview() {
        window.open(this.state.release.href, "_blank", "noopener,noreferrer");
    }

    close() {
        reviewStorage(this.state.release.key, "closed");
        this.state.release = null;
    }
}

patch(WebClient, { components: { ...WebClient.components, ClientReleaseBar } });
