const FLASH_MS = 400;
const VOLUME = 0.2;
const TONES = {
    good: [{ frequency: 1760, seconds: 0.08 }],
    error: [
        { frequency: 330, seconds: 0.15 },
        { frequency: 0, seconds: 0.05 },
        { frequency: 330, seconds: 0.15 },
    ],
};

export class ScanFeedback {
    audio = null;
    flashTimer = null;

    /** @param {"good" | "error"} kind */
    play(kind) {
        this.flash(kind);
        this.sound(kind);
    }

    flash(kind) {
        const { classList } = document.body;
        clearTimeout(this.flashTimer);
        classList.remove("o_direct_scanner_flash_good", "o_direct_scanner_flash_error");
        void document.body.offsetWidth;
        classList.add(`o_direct_scanner_flash_${kind}`);
        this.flashTimer = setTimeout(
            () => classList.remove(`o_direct_scanner_flash_${kind}`),
            FLASH_MS
        );
    }

    sound(kind) {
        try {
            this.audio ||= new AudioContext();
        } catch (error) {
            console.debug("This browser can't play scan sounds", error);
            return;
        }
        if (this.audio.state !== "running") {
            this.audio.resume();
            return;
        }
        let startsAt = this.audio.currentTime;
        for (const { frequency, seconds } of TONES[kind]) {
            if (frequency) {
                this.tone(frequency, startsAt, seconds);
            }
            startsAt += seconds;
        }
    }

    tone(frequency, startsAt, seconds) {
        const oscillator = this.audio.createOscillator();
        const gain = this.audio.createGain();
        oscillator.frequency.value = frequency;
        gain.gain.value = VOLUME;
        oscillator.connect(gain).connect(this.audio.destination);
        oscillator.start(startsAt);
        oscillator.stop(startsAt + seconds);
    }
}
