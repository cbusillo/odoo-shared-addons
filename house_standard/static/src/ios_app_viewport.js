import { onWillDestroy, Plugin, useListener, usePlugin } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { isDisplayStandalone, isIOS } from "@web/core/browser/feature_detection";
import { services } from "@web/core/services";
import { DvuPlugin } from "@web/core/utils/dvu";

export class IosAppViewportPlugin extends Plugin {
    dvu = usePlugin(DvuPlugin);

    setup() {
        if (!isIOS() || !isDisplayStandalone()) {
            return;
        }
        const viewportMeta = document.querySelector("meta[name=viewport]");
        const viewportContent = viewportMeta.content;
        const root = document.documentElement;
        viewportMeta.content = `${viewportContent}, interactive-widget=resizes-content`;
        root.classList.add("o_ios_app_viewport");

        const removeResizeListener = this.dvu.addListener(() => {
            this.fitVisibleHeight();
            this.revealFocusedField();
        });
        useListener(browser.visualViewport, "scroll", () => this.fitVisibleHeight());
        const dropFocus = () => document.activeElement.blur();
        useListener(screen.orientation, "change", dropFocus);
        useListener(document, "visibilitychange", () => {
            if (document.hidden) {
                dropFocus();
            }
        });
        onWillDestroy(() => {
            removeResizeListener();
            viewportMeta.content = viewportContent;
            root.classList.remove("o_ios_app_viewport");
            root.style.removeProperty("--o-visible-height");
        });
        this.fitVisibleHeight();
    }

    get isPinchZoomed() {
        return Math.round(browser.visualViewport.scale * 100) > 100;
    }

    fitVisibleHeight() {
        if (this.isPinchZoomed) {
            return;
        }
        const height = `${browser.visualViewport.height}px`;
        document.documentElement.style.setProperty("--o-visible-height", height);
        browser.scrollTo(0, 0);
    }

    revealFocusedField() {
        if (this.isPinchZoomed) {
            return;
        }
        document.activeElement.scrollIntoView({ block: "nearest" });
    }
}

services.add(IosAppViewportPlugin);
