<template>
    <Field
        :name="name"
        v-model="valueProxy"
        :rules="rules"
        :label="customValidationTexts?.fieldLabel || label || name"
        v-slot="{ field, errors }"
    >
        <div class="number-input dms-input-wrapper">
            <div class="box">
                <button
                    type="button"
                    class="btn btn-secondary btn-icon"
                    :disabled="disabled || isAtMin"
                    :aria-label="$t('actions.decrease') + ' ' + ariaName"
                    @click="stepBy(-step)"
                >−</button>
                <input
                    type="text"
                    inputmode="numeric"
                    :id="goodId"
                    class="dms-input"
                    :class="{ invalid: errors.length > 0 }"
                    v-bind="field"
                    :disabled="disabled"
                    :aria-label="ariaName"
                    :aria-invalid="errors.length > 0 ? 'true' : 'false'"
                    />
                <button
                    type="button"
                    class="btn btn-secondary btn-icon"
                    :disabled="disabled || isAtMax"
                    :aria-label="$t('actions.increase') + ' ' + ariaName"
                    @click="stepBy(step)"
                >+</button>
            </div>

            <div class="invalid-feedback" v-if="errors.length" :id="errorId" aria-live="polite">
                <p v-for="(err, i) in errors" :key="i">{{ err }}</p>
            </div>
        </div>
    </Field>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { Field } from 'vee-validate';
import { fieldProps, getInputUtils } from './inputUtils.js'

//A number with a step either side of it; the limits are kept by the buttons
const emit = defineEmits(['update:modelValue']);
const props = defineProps({
    ...fieldProps,
    //The lowest value; null has no lowest
    min: {
        type: Number,
        default: null
    },
    //The highest value; null has no highest
    max: {
        type: Number,
        default: null
    },
    step: {
        type: Number,
        default: 1
    },
});

const { t } = useI18n();
const { goodId, errorId, valueProxy } = getInputUtils(props, emit);

const ariaName = computed(function () {
    return props.ariaLabel || (props.label ? t(props.label) : props.name);
});

const isAtMin = computed(function () {
    return props.min !== null && startValue() <= props.min;
});

const isAtMax = computed(function () {
    return props.max !== null && startValue() >= props.max;
});

//The number the buttons step from; a text that is not a number starts from the lowest
function startValue() {
    const current = Number(valueProxy.value);
    if (valueProxy.value === '' || valueProxy.value === null || Number.isNaN(current)) {
        return props.min ?? 0;
    }
    return current;
}

function clampValue(value) {
    if (props.min !== null && value < props.min) {
        return props.min;
    }
    if (props.max !== null && value > props.max) {
        return props.max;
    }
    return value;
}

function stepBy(delta) {
    valueProxy.value = clampValue(startValue() + delta);
}
</script>
