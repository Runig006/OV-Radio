<template>
    <Field
        :name="name"
        v-model="valueProxy"
        :rules="rules"
        :label="customValidationTexts?.fieldLabel || label || name"
        v-slot="{ field, errors }"
    >
        <DialSlider
            class="dial-input"
            :input-id="goodId"
            :model-value="Number(valueProxy)"
            :min="min"
            :max="max"
            :step="step"
            :disabled="disabled"
            :aria-label="ariaName"
            :invalid="errors.length > 0"
            :end-text="shownValue"
            @update:model-value="changeValue"
            @blur="field.onBlur"
        />

        <div class="invalid-feedback" v-if="errors.length" :id="errorId" aria-live="polite">
            <p v-for="(err, i) in errors" :key="i">{{ err }}</p>
        </div>
    </Field>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { Field } from 'vee-validate';
import DialSlider from './DialSlider.vue';
import { fieldProps, getInputUtils } from './inputUtils.js'

//A form field for a number between two limits: the dial of the app, with the value written beside it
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

function changeValue(value) {
    valueProxy.value = value;
}
</script>
