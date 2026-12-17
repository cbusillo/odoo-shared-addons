import { signal } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";

const { DateTime } = luxon;

// Its own database, not Odoo's cache: that one writes with relaxed durability
// and may be deleted when its version changes.
export const SCAN_DATABASE = "direct_scanner";
const STORE = "scans";
const VERSION = 1;
const SHOWN_WHILE_FORGETTING = 10;
export const KEPT_SCANS = 200;
const KEPT_DAYS = 7;

export const SCAN_STATE = {
    waiting: "waiting",
    used: "used",
    review: "review",
    dismissed: "dismissed",
    refused: "refused",
    test: "test",
};
const UNFINISHED = [SCAN_STATE.waiting, SCAN_STATE.review];

function settled(request) {
    return new Promise((resolve, reject) => {
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
    });
}

function committed(transaction) {
    return new Promise((resolve, reject) => {
        transaction.oncomplete = () => resolve();
        transaction.onerror = () => reject(transaction.error);
        transaction.onabort = () => reject(transaction.error || new DOMException("Aborted", "AbortError"));
    });
}

function openDatabase() {
    const request = indexedDB.open(SCAN_DATABASE, VERSION);
    request.onupgradeneeded = () => {
        const store = request.result.createObjectStore(STORE, { keyPath: "id" });
        store.createIndex("owner", "owner");
    };
    return settled(request);
}

/**
 * Every scan this window received, newest first. With an owner, each scan is
 * written to this computer before Odoo signals that it was counted, and the
 * owner's unfinished scans come back after a reload.
 */
export class ScanLog {
    /** @type {import("@odoo/owl").Signal<object[]>} */
    entries = signal([]);
    /** @type {import("@odoo/owl").Signal<string>} */
    problem = signal("");
    nextSequence = 1;
    database = null;
    writes = new Map();
    lastWrite = Promise.resolve();

    /** @param {{ owner?: string | null }} [options] the database and user whose scans these are */
    constructor({ owner = null } = {}) {
        this.owner = owner;
        this.ready = owner ? this.open() : Promise.resolve();
    }

    get isDurable() {
        return Boolean(this.owner);
    }

    /** @private */
    async open() {
        let saved;
        try {
            this.database = await openDatabase();
            const store = this.database.transaction(STORE, "readonly").objectStore(STORE);
            saved = await settled(store.index("owner").getAll(this.owner));
        } catch (error) {
            this.fail(error);
            return;
        }
        saved.sort((a, b) => b.sequence - a.sequence);
        const oldest = DateTime.now().minus({ days: KEPT_DAYS });
        const isKept = (record, index) =>
            UNFINISHED.includes(record.state) ||
            (index < KEPT_SCANS && DateTime.fromISO(record.at) > oldest);
        const kept = saved.filter(isKept);
        this.forget(saved.filter((record, index) => !isKept(record, index)));
        const base = saved[0]?.sequence || 0;
        const arrivedMeanwhile = this.entries().map((entry) => ({
            ...entry,
            sequence: base + entry.sequence,
        }));
        this.nextSequence = base + this.nextSequence;
        this.entries.set([...arrivedMeanwhile, ...kept.map(revive)]);
        for (const entry of kept.filter((record) => record.state === SCAN_STATE.waiting)) {
            this.update(entry, {
                state: SCAN_STATE.review,
                outcome: _t("The page closed before Odoo used this scan. Check it, then use or dismiss it."),
            });
        }
    }

    /** @private */
    forget(records) {
        if (!records.length) {
            return;
        }
        const transaction = this.database.transaction(STORE, "readwrite", { durability: "strict" });
        for (const { id } of records) {
            transaction.objectStore(STORE).delete(id);
        }
    }

    /** @private */
    fail(error) {
        console.warn("This computer couldn't keep the scans", error);
        this.problem.set(
            _t(
                "This computer couldn't keep the scans. They stay only until this page closes, and Odoo sounds an error for each one."
            )
        );
    }

    /**
     * @param {object} fields
     * @returns {object} the entry, already in the list
     */
    add(fields) {
        const entry = {
            id: crypto.randomUUID(),
            sequence: this.nextSequence++,
            at: DateTime.now(),
            state: SCAN_STATE.waiting,
            ...fields,
        };
        const entries = [entry, ...this.entries()];
        this.entries.set(this.isDurable ? entries : entries.slice(0, SHOWN_WHILE_FORGETTING));
        this.write(entry);
        return entry;
    }

    /** @returns {object | undefined} the entry as changed */
    update(entry, changes) {
        let changed;
        this.entries.set(
            this.entries().map((current) => {
                if (current.id !== entry?.id) {
                    return current;
                }
                changed = { ...current, ...changes };
                return changed;
            })
        );
        if (changed) {
            this.write(changed);
        }
        return changed;
    }

    /** @returns {Promise<boolean>} whether this computer kept the entry as last written */
    saved(entry) {
        return this.writes.get(entry?.id) || Promise.resolve(!this.isDurable);
    }

    /** @private */
    write(entry) {
        if (!this.isDurable) {
            return;
        }
        // Writes finish in arrival order, so a scan is never confirmed before the one before it.
        const written = this.lastWrite.then(() => this.put(entry));
        this.lastWrite = written;
        this.writes.set(entry.id, written);
    }

    /** @private */
    async put(written) {
        await this.ready;
        if (!this.database) {
            return false;
        }
        // Opening may have renumbered a scan that arrived meanwhile.
        const entry = this.entries().find(({ id }) => id === written.id) || written;
        const record = {
            id: entry.id,
            owner: this.owner,
            sequence: entry.sequence,
            code: entry.code,
            state: entry.state,
            outcome: entry.outcome,
            target: entry.target || "",
            at: entry.at.toISO(),
        };
        try {
            const transaction = this.database.transaction(STORE, "readwrite", { durability: "strict" });
            transaction.objectStore(STORE).put(record);
            await committed(transaction);
            return true;
        } catch (error) {
            this.fail(error);
            return false;
        }
    }

    close() {
        this.database?.close();
        this.database = null;
    }
}

function revive(record) {
    return { ...record, at: DateTime.fromISO(record.at) };
}
