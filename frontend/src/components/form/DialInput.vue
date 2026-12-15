<template>
    <Field
        :name="name"
        v-model="valueProxy"
        :rules="rules"
        :label="customValidationTexts?.fieldLabel || label || name"
        v-slot="{ field, errors }"
    >
        <div class="dial-input">
            <input
                type="range"
                :id="goodId"
                :min="min"
                :max="max"
                :step="step"
                :value="valueProxy"
                :disabled="disabled"
                :aria-label="ariaName"
                :aria-invalid="errors.length > 0 ? 'true' : 'false'"
                @input="changeValue"
                @blur="field.onBlur"
                />
            <output>{{ shownValue }}</output>
        </div>

        <div class="invalid-feedback" v-if="errors.length" :id="errorId" aria-live="polite">
            <p v-for="(err, i) in errors" :key="i">{{ err }}</p>
        </div>
    </Field>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { Field } from 'vee-validate';
import { fieldProps, getInputUtils } from './inputUtils.js'

//A slider for a number between two limits, with the value written beside it
const emit = defineEmits(['update:modelValue']);
const props = defineProps({
    ...fieldProps,
    //The lowest value
    min: {
        type: Number,
        required: true
    },
    //The highest value
    max: {
        type: Number,
        required: true
    },
    step: {
        type: Number,
        default: 0.01
    },
});

const { locale, t } = useI18n();
const { goodId, errorId, valueProxy } = getInputUtils(props, emit);

const ariaName = computed(function () {
    return props.ariaLabel || (props.label ? t(props.label) : props.name);
});

const shownValue = computed(function () {
    return Number(valueProxy.value).toLocaleString(locale.value, {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
    });
});

function changeValue(event) {
    valueProxy.value = Number(event.target.value);
}
</script>
