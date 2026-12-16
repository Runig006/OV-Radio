<template>
    <Field :name="name" v-model="valueProxy" :rules="rules" :label="customValidationTexts?.fieldLabel || label || name" :initial-value="modelValue" v-slot="{ field, errors }">
        <!-- Stepper: a number with a button either side of it (ported from the OV-Radio input) -->
        <div v-if="stepper" class="number-input dms-input-wrapper" :class="style?.classes">
            <div class="box">
                <button
                    type="button"
                    class="btn btn-secondary btn-icon"
                    :disabled="disabled || isAtMin"
                    :aria-label="$t('actions.decrease') + ' ' + ariaName"
                    @click="stepBy(-stepSize)"
                >−</button>
                <input
                    type="text"
                    inputmode="numeric"
                    :id="goodId"
                    :name="name"
                    class="dms-input"
                    :class="[{ invalid: errors.length > 0 }, style?.inputClasses]"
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
                    @click="stepBy(stepSize)"
                >+</button>
            </div>

            <div class="invalid-feedback" v-if="errors.length" :id="errorId" aria-live="polite">
                <p v-for="(err, i) in errors" :key="i">{{ err }}</p>
            </div>
        </div>
        <div v-else class="dms-input-wrapper" :class="[style?.classes ]">
            <label v-if="label" :for="goodId" :class="style?.labelClasses">
                <span v-html="$t(label)"></span>
                <span v-if="showRequiredMark" class="dms-required-asterisk">*</span>
            </label>
            <input type="number"
                :id="goodId" 
                :name="name" 

                :placeholder="placeholder" 
                :disabled="disabled"

                v-bind="field"

                :min="min"
                :max="max"
                :step="decimals ? 1 / Math.pow(10, decimals) : step"

                class="dms-input"
                :class="[{
                    disabled: disabled, 
                    invalid: errors && errors.length > 0
                },style?.inputClasses]"
                
                :aria-label="ariaLabel || (label ? $t(label) : name)"
                :aria-invalid="errors.length > 0 ? 'true' : 'false'"               
            />
            <label v-if="label" :for="goodId" class="dms-floating-label" :class="style?.labelClasses">
                <span v-html="$t(label)"></span>
                <span v-if="showRequiredMark" class="dms-required-asterisk">*</span>
            </label>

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
import { fieldProps, getInputUtils } from './shareThings.js';

const emit = defineEmits(['update:modelValue'])
const props = defineProps({ ...fieldProps,
    min: {
        type: Number,
        default: undefined
    },
    max: {
        type: Number,
        default: undefined
    },
    decimals: {
        type: Number,
        default: undefined
    },
    //Step of the native input; with stepper, how much each button moves
    step: {
        type: Number,
        default: undefined
    },
    //Port from OV-Radio: a text input with a - and a + button either side, the limits kept by the buttons
    stepper: {
        type: Boolean,
        default: false
    },
});
const { t } = useI18n();
const { goodId, errorId, valueProxy, showRequiredMark } = getInputUtils(props, emit);

const stepSize = computed(() => props.step ?? 1);
const ariaName = computed(() => props.ariaLabel || (props.label ? t(props.label) : props.name));
const isAtMin = computed(() => props.min != null && startValue() <= props.min);
const isAtMax = computed(() => props.max != null && startValue() >= props.max);

//The number the buttons step from; a text that is not a number starts from the lowest
function startValue() {
    const current = Number(valueProxy.value);
    if (valueProxy.value === '' || valueProxy.value === null || valueProxy.value === undefined || Number.isNaN(current)) {
        return props.min ?? 0;
    }
    return current;
}

function clampValue(value) {
    if (props.min != null && value < props.min) {
        return props.min;
    }
    if (props.max != null && value > props.max) {
        return props.max;
    }
    return value;
}

function stepBy(delta) {
    valueProxy.value = clampValue(startValue() + delta);
}

</script>