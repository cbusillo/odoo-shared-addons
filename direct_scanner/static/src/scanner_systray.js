import { Component, onWillStart, proxy, usePlugin } from "@odoo/owl";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { _t } from "@web/core/l10n/translation";
import { ORM } from "@web/core/orm_plugin";
import { registry } from "@web/core/registry";
import { UIPlugin } from "@web/core/ui/ui_plugin";
import { DirectScannerPlugin, canUseDirectScanner } from "./direct_scanner_plugin";

class ScannerPanel extends Component {
    static template = "direct_scanner.ScannerPanel";

    setup() {
        this.scanner = usePlugin(DirectScannerPlugin);
        this.orm = usePlugin(ORM);
        this.mode = this.isConnected ? "keyboard" : "direct";
        this.state = proxy({ guides: [], chosenId: null });
        onWillStart(async () => {
            this.state.guides = await this.orm.call("direct.scanner", "setup_guides", []);
            this.state.chosenId = this.state.guides[0]?.id;
        });
    }

    get isConnected() {
        return this.scanner.scanners().length > 0;
    }

    get status() {
        if (!this.isConnected) {
            return _t("No scanner connected");
        }
        const names = this.scanner.scanners().map((device) => device.productName);
        return _t("Connected: %s", names.filter(Boolean).join(", ") || _t("scanner"));
    }

    get steps() {
        const guide = this.state.guides.find(({ id }) => id === this.state.chosenId);
        return guide?.[this.mode] || [];
    }

    chooseModel(event) {
        this.state.chosenId = Number(event.target.value);
    }

    get intro() {
        return this.mode === "direct"
            ? _t("To send scans straight to Odoo, scan these in order:")
            : _t("To make the scanner type like a keyboard again, scan these in order:");
    }
}

export class ScannerSystray extends Component {
    static template = "direct_scanner.ScannerSystray";
    static components = { Dropdown, ScannerPanel };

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
}

registry
    .category("systray")
    .add(
        "direct_scanner.status",
        { Component: ScannerSystray, isDisplayed: canUseDirectScanner },
        { sequence: 30 }
    );
