import { Component, usePlugin } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { UIPlugin } from "@web/core/ui/ui_plugin";
import { DirectScannerPlugin, canUseDirectScanner } from "./direct_scanner_plugin";

export class ScannerSystray extends Component {
    static template = "direct_scanner.ScannerSystray";

    setup() {
        this.scanner = usePlugin(DirectScannerPlugin);
        this.ui = usePlugin(UIPlugin);
    }

    get isConnected() {
        return this.scanner.scanners().length > 0;
    }

    get label() {
        return this.isConnected ? _t("Scanner connected") : _t("Connect scanner");
    }

    get details() {
        const names = this.scanner.scanners().map((device) => device.productName);
        return names.filter(Boolean).join(", ") || this.label;
    }
}

registry
    .category("systray")
    .add(
        "direct_scanner.status",
        { Component: ScannerSystray, isDisplayed: canUseDirectScanner },
        { sequence: 30 }
    );
