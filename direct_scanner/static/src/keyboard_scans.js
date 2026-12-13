const LONGEST_KEY_GAP_MS = 30;
const SHORTEST_CODE = 4;
const END_KEYS = ["Enter", "Tab"];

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
    add({ key, ctrlKey, metaKey }, now) {
        if (key === "Shift") {
            return false;
        }
        const isTooSlow = this.lastKeyAt !== null && now - this.lastKeyAt > LONGEST_KEY_GAP_MS;
        if (END_KEYS.includes(key)) {
            const isScan = this.keyCount >= SHORTEST_CODE && !isTooSlow;
            this.restart();
            return isScan;
        }
        if (key?.length !== 1 || ctrlKey || metaKey) {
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
