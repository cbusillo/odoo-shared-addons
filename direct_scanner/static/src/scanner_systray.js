import {
    Component,
    onWillDestroy,
    onWillStart,
    proxy,
    signal,
    t,
    useEffect,
    useListener,
    usePlugin,
    useProps,
    xml,
} from "@odoo/owl";
import { isMobileOS } from "@web/core/browser/feature_detection";
import { Dialog } from "@web/core/dialog/dialog";
import { DialogPlugin } from "@web/core/dialog/dialog_plugin";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { _t } from "@web/core/l10n/translation";
import { NotificationPlugin } from "@web/core/notifications/notification_plugin";
import { ORM } from "@web/core/orm_plugin";
import { registry } from "@web/core/registry";
import { UIPlugin } from "@web/core/ui/ui_plugin";
import { session } from "@web/session";
import { DirectScannerPlugin, canUseDirectScanner } from "./direct_scanner_plugin";
import { KeyboardScanDetector } from "./keyboard_scans";
import { SCAN_STATE } from "./scan_log";

const { DateTime } = luxon;

const CHOSEN_MODEL_KEY = "direct_scanner.model_id";
const SHOWN_SCANS = 10;
export const NO_SWITCH_OFFER_KEY = "direct_scanner.no_switch_offer";

function isMadeBy(guide, device) {
    return (
        guide.supports_hid_pos &&
        guide.usb_vendor_id !== null &&
        guide.usb_vendor_id === device.vendorId
    );
}

function recognizesExactly(guide, device) {
    return isMadeBy(guide, device) && guide.usb_product_id === device.productId;
}

function recognizesMaker(guide, device) {
    return isMadeBy(guide, device) && guide.usb_product_id === null;
}

function canShowBrowserHint() {
    return Boolean(session.direct_scanner_enabled) && !isMobileOS();
}

class ScannerPanel extends Component {
    static template = "direct_scanner.ScannerPanel";
    props = useProps({ mode: t.string().optional() });

    setup() {
        this.scanner = usePlugin(DirectScannerPlugin);
        this.orm = usePlugin(ORM);
        this.hasWebHid = canUseDirectScanner();
        this.mode = this.props.mode || (this.isConnected ? "keyboard" : "direct");
        this.dialog = usePlugin(DialogPlugin);
        this.state = proxy({ guides: [], chosenId: null });
        onWillStart(async () => {
            if (!this.hasWebHid) {
                return;
            }
            this.state.guides = await this.orm.call("direct.scanner", "setup_guides", []);
            const detectedId = this.props.mode ? undefined : this.detectedId();
            this.state.chosenId = detectedId ?? this.rememberedId() ?? this.state.guides[0]?.id;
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

    get companyGuides() {
        return this.state.guides.filter((guide) => guide.is_company_model);
    }

    get otherGuides() {
        return this.state.guides.filter((guide) => !guide.is_company_model);
    }

    get chosenGuide() {
        return this.state.guides.find(({ id }) => id === this.state.chosenId);
    }

    get typesLikeKeyboard() {
        return this.chosenGuide?.supports_hid_pos === false;
    }

    get steps() {
        return this.chosenGuide?.[this.mode] || [];
    }

    detectedId() {
        const devices = this.scanner.scanners();
        const findGuide = (recognizes) =>
            this.state.guides.find((guide) => devices.some((device) => recognizes(guide, device)));
        const guide = findGuide(recognizesExactly) || findGuide(recognizesMaker);
        if (guide) {
            this.remember(guide.id);
        }
        return guide?.id;
    }

    rememberedId() {
        const id = Number(localStorage.getItem(CHOSEN_MODEL_KEY));
        return this.state.guides.some((guide) => guide.id === id) ? id : undefined;
    }

    remember(id) {
        localStorage.setItem(CHOSEN_MODEL_KEY, String(id));
    }

    openTest() {
        this.dialog.add(ScannerTestDialog);
    }

    get recentScans() {
        return this.scanner.log
            .entries()
            .filter(({ state }) => state !== SCAN_STATE.review)
            .slice(0, SHOWN_SCANS);
    }

    get tally() {
        const counts = {};
        for (const { state } of this.scanner.log.entries()) {
            counts[state] = (counts[state] || 0) + 1;
        }
        const total = Object.entries(counts)
            .filter(([state]) => state !== SCAN_STATE.test)
            .reduce((sum, [, count]) => sum + count, 0);
        return _t(
            "On this computer: %(total)s scans, %(waiting)s waiting, %(held)s to check, %(refused)s refused, %(dismissed)s dismissed.",
            {
                total,
                waiting: counts[SCAN_STATE.waiting] || 0,
                held: counts[SCAN_STATE.review] || 0,
                refused: counts[SCAN_STATE.refused] || 0,
                dismissed: counts[SCAN_STATE.dismissed] || 0,
            }
        );
    }

    timeOf(scan) {
        return scan.at.toLocaleString(DateTime.TIME_WITH_SECONDS);
    }

    chooseModel(event) {
        this.state.chosenId = Number(event.target.value);
        this.remember(this.state.chosenId);
    }

    get intro() {
        return this.mode === "direct"
            ? _t("To send scans straight to Odoo, scan these in order:")
            : _t("To make the scanner type like a keyboard again, scan these in order:");
    }
}

export class ScannerTestDialog extends Component {
    static template = "direct_scanner.ScannerTestDialog";
    static components = { Dialog };
    title = _t("Test the scanner");

    setup() {
        this.scanner = usePlugin(DirectScannerPlugin);
        this.test = this.scanner.startTest();
        onWillDestroy(() => this.test.stop());
        const typed = new KeyboardScanDetector();
        useListener(
            window,
            "keydown",
            (event) => {
                if (typed.add(event, event.timeStamp)) {
                    // The Enter that ends a typed code must not press Done.
                    event.preventDefault();
                    event.stopPropagation();
                    this.addTyped(typed.code);
                }
            },
            { capture: true }
        );
    }

    addTyped(code) {
        const read = {
            id: crypto.randomUUID(),
            code,
            at: DateTime.now(),
            isGood: false,
            outcome: _t(
                "Typed like a keyboard, not sent straight to Odoo. Print the setup card and scan its codes."
            ),
        };
        this.test.reads.set([read, ...this.test.reads()]);
    }

    get status() {
        const names = this.scanner.scanners().map((device) => device.productName || _t("scanner"));
        return names.length
            ? _t("Connected: %s", names.join(", "))
            : _t("No scanner connected. The test keeps waiting until it is plugged back in.");
    }

    get total() {
        const reads = this.test.reads();
        const arrived = reads.filter(({ isGood }) => isGood).length;
        return _t("%(arrived)s of %(total)s scans arrived straight to Odoo.", {
            arrived,
            total: reads.length,
        });
    }

    timeOf(read) {
        return read.at.toLocaleString(DateTime.TIME_WITH_SECONDS);
    }
}

class ScannerSetupDialog extends Component {
    static components = { Dialog, ScannerPanel };
    static template = xml`
        <Dialog title="this.title" size="'sm'" footer="false">
            <div class="o_direct_scanner_panel"><ScannerPanel mode="'direct'"/></div>
        </Dialog>`;
    title = _t("Send scans straight to Odoo");
}

export class ScannerSystray extends Component {
    static template = "direct_scanner.ScannerSystray";
    static components = { Dropdown, ScannerPanel };

    setup() {
        this.scanner = usePlugin(DirectScannerPlugin);
        this.ui = usePlugin(UIPlugin);
        if (canUseDirectScanner() && !isMobileOS()) {
            this.dialog = usePlugin(DialogPlugin);
            this.notification = usePlugin(NotificationPlugin);
            const typedScans = new KeyboardScanDetector();
            useListener(
                window,
                "keydown",
                (event) => {
                    if (typedScans.add(event, event.timeStamp) && !this.scanner.isTesting) {
                        this.offerDirectMode();
                    }
                },
                { capture: true, passive: true }
            );
            // An open dialog holds the screen until it is answered: the offer
            // waits until the page is on top again, unless another tab was
            // told not to ask meanwhile.
            this.isOffering = signal(false);
            useEffect(() => {
                if (this.isOffering() && this.ui.activeElement() === document) {
                    if (localStorage.getItem(NO_SWITCH_OFFER_KEY)) {
                        this.isOffering.set(false);
                        return;
                    }
                    return this.showOffer();
                }
            });
        }
    }

    offerDirectMode() {
        if (this.hasOffered || localStorage.getItem(NO_SWITCH_OFFER_KEY)) {
            return;
        }
        this.hasOffered = true;
        this.isOffering.set(true);
    }

    showOffer() {
        let isHeldBack = false;
        const close = this.notification.add(
            _t(
                "A scanner typed that code like a keyboard. It can send scans straight to Odoo instead, so a code never lands in the wrong field."
            ),
            {
                title: _t("Switch the scanner?"),
                type: "info",
                sticky: true,
                buttons: [
                    {
                        name: _t("Show the codes"),
                        primary: true,
                        onClick: () => {
                            close();
                            this.dialog.add(ScannerSetupDialog);
                        },
                    },
                    { name: _t("Not now"), onClick: () => close() },
                    {
                        name: _t("Don't ask on this computer"),
                        onClick: () => {
                            localStorage.setItem(NO_SWITCH_OFFER_KEY, "1");
                            close();
                        },
                    },
                ],
                onClose: () => {
                    if (!isHeldBack) {
                        this.isOffering.set(false);
                    }
                },
            }
        );
        return () => {
            isHeldBack = true;
            close();
        };
    }

    get isConnected() {
        return this.scanner.scanners().length > 0;
    }

    get label() {
        if (!canUseDirectScanner()) {
            return _t("Scanner");
        }
        return this.isConnected ? _t("Scanner connected") : _t("Connect scanner");
    }
}

registry.category("systray").add(
    "direct_scanner.status",
    {
        Component: ScannerSystray,
        isDisplayed: () => canUseDirectScanner() || canShowBrowserHint(),
    },
    { sequence: 30 }
);
