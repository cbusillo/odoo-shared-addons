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
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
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
import { KeyboardScanDetector, practiceKeyEvents } from "./keyboard_scans";

const { DateTime } = luxon;

const CHOSEN_MODEL_KEY = "direct_scanner.model_id";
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

// Bases of different models differ by what the browser reports: their name and USB ids.
/** @param {{ productName: string, vendorId: number, productId: number }} device */
function describeDevice({ productName, vendorId, productId }) {
    const ids = [vendorId, productId].map((id) => id.toString(16).padStart(4, "0")).join(":");
    return `${productName || _t("scanner")} (${ids})`;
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
        this.dialog = usePlugin(DialogPlugin);
        this.notification = usePlugin(NotificationPlugin);
        this.hasWebHid = canUseDirectScanner();
        this.mode = this.props.mode || (this.isConnected ? "keyboard" : "direct");
        this.state = proxy({ guides: [], chosenId: null, test: null });
        onWillDestroy(() => this.stopTest?.());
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
        return _t("Connected: %s", this.scanner.scanners().map(describeDevice).join(", "));
    }

    firmwareLabel(reading) {
        if (!reading.serial) {
            return reading.kind === "scanner" ? _t("Scanner not checked yet") : _t("Firmware not checked yet");
        }
        const kind = reading.kind === "base" ? _t("Base") : _t("Scanner");
        const version = reading.version || _t("Unknown firmware");
        const values = { device: kind, serial: reading.serial, version, minimum: reading.minimum };
        if (reading.status === "outdated") {
            return _t(
                "%(device)s %(serial)s · %(version)s, needs %(minimum)s or newer · Update with EZConfig",
                values
            );
        }
        return _t("%(device)s %(serial)s · %(version)s", values);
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

    async forgetScanner() {
        const device = await this.scanner.scannerToForget();
        if (!device) {
            this.notification.add(_t("This site has no available scanner to forget."), {
                type: "info",
            });
            return;
        }
        if (typeof device.forget !== "function") {
            this.notification.add(
                _t("Remove this scanner in the browser's site settings."),
                { type: "info" }
            );
            return;
        }
        this.dialog.add(ConfirmationDialog, {
            body: _t(
                "Forget %s for this site? To use it here again, click Connect scanner.",
                describeDevice(device)
            ),
            confirmLabel: _t("Forget scanner"),
            confirm: () => this.scanner.forgetDevice(device),
            cancel: () => {},
            cancelLabel: _t("Cancel"),
        });
    }

    async testScan() {
        this.stopTest?.();
        const { result, stop } = this.scanner.startTestScan();
        this.stopTest = stop;
        this.state.test = { isWaiting: true, message: _t("Scan any barcode now.") };
        const outcome = await result;
        if (this.stopTest !== stop) {
            return;
        }
        this.stopTest = null;
        this.state.test =
            outcome.status === "cancelled"
                ? null
                : {
                      isWaiting: false,
                      isGood: outcome.status === "arrived",
                      message: this.testResult(outcome),
                  };
    }

    testResult({ status, scan }) {
        if (status === "timedOut") {
            return _t(
                "Nothing arrived in 10 seconds. If the scanner beeped, it's typing like a keyboard. Print its setup card, scan the codes under Send scans straight to Odoo, then test again."
            );
        }
        if (status === "refused") {
            return this.scanner.refusalMessage(scan);
        }
        return _t(
            "%s arrived straight to Odoo. The scanner is connected and in the right mode.",
            scan.code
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
                    if (!practiceKeyEvents.has(event) && typedScans.add(event, event.timeStamp)) {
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

    get needsFirmwareUpdate() {
        return Boolean(this.outdatedFirmware.length);
    }

    get outdatedFirmware() {
        return this.scanner.firmwareReadings().filter(({ status }) => status === "outdated");
    }

    get label() {
        if (this.needsFirmwareUpdate) {
            if (this.outdatedFirmware.length === 1 && !this.ui.isSmall()) {
                const [{ kind }] = this.outdatedFirmware;
                return kind === "base"
                    ? _t("Base firmware update needed")
                    : _t("Scanner firmware update needed");
            }
            return _t("Firmware update needed");
        }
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
