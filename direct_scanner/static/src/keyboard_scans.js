export const practiceKeyEvents = new WeakSet();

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
        this.keyCount = 0;
        this.lastKeyAt = null;
    }

    /**
     * @param {KeyboardEvent} event
     * @param {number} now
     * @returns {boolean} whether this key ends a code typed at scanner speed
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
            this.keyCount = isTooSlow ? 0 : this.keyCount;
            return false;
        }
        if (END_KEYS.includes(key)) {
            const isScan = this.keyCount >= SHORTEST_CODE && !isTooSlow;
            this.restart();
            return isScan;
        }
        if (key?.length !== 1) {
            this.restart();
            return false;
        }
        if (isTooSlow) {
            this.keyCount = 0;
        }
        this.keyCount += 1;
        this.lastKeyAt = now;
        return false;
    }
}
