if (typeof Intl.DurationFormat !== "function") {
    Intl.DurationFormat = class OdooDurationFormatFallback {
        constructor(locale, { style, hoursDisplay, minutesDisplay, secondsDisplay }) {
            const units = [
                ["hour", hoursDisplay],
                ["minute", minutesDisplay],
                ["second", secondsDisplay],
            ];
            this.units = units.map(([unit, display]) => ({
                unit,
                display,
                formatter: new Intl.NumberFormat(
                    locale,
                    style === "digital"
                        ? { useGrouping: false, minimumIntegerDigits: unit === "hour" ? 1 : 2 }
                        : { style: "unit", unit, unitDisplay: "narrow" }
                ),
            }));
        }

        formatToParts(duration) {
            return this.units.flatMap(({ unit, display, formatter }) => {
                const value = duration[`${unit}s`];
                if (!value && display !== "always") {
                    return [];
                }
                return formatter.formatToParts(value).map((part) => ({ ...part, unit }));
            });
        }
    };
}
