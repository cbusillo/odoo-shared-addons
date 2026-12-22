import { findHoneywellCommand, readHoneywellReply } from "./scan_report";

const VERSION_WAIT_MS = 1500;
const MAX_REPLY_LENGTH = 2048;

export class HoneywellFirmware {
    pending = null;
    nextCheck = {};

    constructor(device, layout) {
        this.device = device;
        this.layout = layout;
        this.base = device.productId === 0x1193;
        this.readings = this.base ? { base: null, scanner: null } : { scanner: null };
    }

    query(kind) {
        const relay = this.base && kind === "scanner";
        const report = findHoneywellCommand(this.device.collections, relay ? ":*:REVINF." : "REVINF.");
        if (!report) {
            return Promise.resolve(null);
        }
        return new Promise((resolve) => {
            const timer = setTimeout(() => this.cancel(), VERSION_WAIT_MS);
            const finish = (result) => {
                clearTimeout(timer);
                resolve(result);
            };
            this.pending = { kind, text: "", finish };
            this.device.sendReport(report.reportId, report.data).catch(() => {
                if (this.pending?.finish === finish) {
                    this.cancel();
                }
            });
        });
    }

    cancel() {
        this.finish(null);
    }

    finish(result) {
        const pending = this.pending;
        this.pending = null;
        pending?.finish(result);
    }

    consume(data) {
        const reply = readHoneywellReply(this.layout, data);
        if (!reply) {
            return false;
        }
        const pending = this.pending;
        if (!pending || /^(?::\*:)?BEPEMN/.test(reply.text)) {
            return true;
        }
        if (!reply.text) {
            pending.text = "";
            return true;
        }
        if (/^(?::\*:)?REVINFProduct Name:/.test(reply.text)) {
            pending.text = reply.text;
        } else if (pending.text) {
            pending.text += reply.text;
        } else {
            return true;
        }
        if (pending.text.length > MAX_REPLY_LENGTH) {
            this.cancel();
        } else if (!reply.continued) {
            const product = /REVINFProduct Name: ([^\r\n]+)/.exec(pending.text)?.[1] || "";
            const isBase = /\b(?:14XX|CCB)\b/i.test(product);
            if ((pending.kind === "base") === isBase && pending.text.endsWith("\x06.")) {
                this.finish({
                    kind: pending.kind,
                    serial: /^Serial Number: *([\w-]+) *\r?$/m.exec(pending.text)?.[1],
                    version: /^Software Part Number: *([^\r\n]+)\r?$/m.exec(pending.text)?.[1]?.trim(),
                });
            } else {
                pending.text = "";
            }
        }
        return true;
    }
}
