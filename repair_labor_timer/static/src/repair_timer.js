import { Component, proxy, useOnChange, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { FloatTimeField, floatTimeField } from "@web/views/fields/float_time/float_time_field";
import { formatFloatTime } from "@web/views/fields/formatters";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const secondsPerMinute = 60;
const minutesPerHour = 60;
const millisecondsPerSecond = 1000;

class RepairElapsedTimer extends Component {
    static template = "repair_labor_timer.RepairElapsedTimer";
    props = useProps(standardFieldProps);

    setup() {
        this.clock = proxy({ seconds: this.elapsedSeconds });
        useOnChange(
            () => [this.elapsedSeconds],
            (elapsedSeconds) => {
                this.clock.seconds = elapsedSeconds;
                const observedAt = Date.now();
                const interval = setInterval(() => {
                    this.clock.seconds =
                        elapsedSeconds + Math.max(0, Date.now() - observedAt) / millisecondsPerSecond;
                }, millisecondsPerSecond);
                return () => clearInterval(interval);
            }
        );
    }

    get elapsedSeconds() {
        return this.props.record.data[this.props.name];
    }

    get duration() {
        const minutes = Math.floor(this.clock.seconds / secondsPerMinute);
        return formatFloatTime(minutes, { unit: "minutes", numeric: true });
    }
}

class RepairRecordedDuration extends FloatTimeField {
    get formattedValue() {
        const hours = this.props.record.data[this.props.name];
        if (hours > 0 && hours < 1 / minutesPerHour) {
            return _t("Under 1 min");
        }
        return super.formattedValue;
    }
}

registry.category("fields").add("repair_elapsed_timer", {
    component: RepairElapsedTimer,
    supportedTypes: ["integer"],
});
registry.category("fields").add("repair_recorded_duration", {
    ...floatTimeField,
    component: RepairRecordedDuration,
});
