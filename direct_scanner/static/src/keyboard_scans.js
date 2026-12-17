const LONGEST_KEY_GAP_MS = 30;
const SHORTEST_CODE = 4;
const END_KEYS = ["Enter", "Tab"];
const CASE_KEYS = ["Shift", "CapsLock"];

function isTypedByHand({ repeat, isComposing, altKey, ctrlKey, metaKey }) {
    return Boolean(repeat || isComposing || altKey || ctrlKey || metaKey);
}

export class KeyboardScanDetector {
    constructor() {
        this.restart();
    }

    restart() {
        this.keys = [];
        this.lastKeyAt = null;
    }

    get keyCount() {
        return this.keys.length;
    }

    /**
     * @param {KeyboardEvent} event
     * @param {number} now
     * @returns {boolean} whether this key ends a code typed at scanner speed, which is then in `code`
     */
    add(event, now) {
        const { key } = event;
        const isTooSlow = this.lastKeyAt !== null && now - this.lastKeyAt > LONGEST_KEY_GAP_MS;
        if (isTypedByHand(event)) {
            this.restart();
            return false;
        }
        if (CASE_KEYS.includes(key)) {
            this.lastKeyAt = isTooSlow ? null : now;
            this.keys = isTooSlow ? [] : this.keys;
            return false;
        }
        if (END_KEYS.includes(key)) {
            const isScan = this.keyCount >= SHORTEST_CODE && !isTooSlow;
            this.code = isScan ? this.keys.join("") : "";
            this.restart();
            return isScan;
        }
        if (key?.length !== 1) {
            this.restart();
            return false;
        }
        if (isTooSlow) {
            this.keys = [];
        }
        this.keys.push(key);
        this.lastKeyAt = now;
        return false;
    }
}
