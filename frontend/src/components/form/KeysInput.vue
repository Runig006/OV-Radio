<template>
    <Field
        :name="name"
        v-model="valueProxy"
        :rules="rules"
        :label="customValidationTexts?.fieldLabel || label || name"
        v-slot="{ errors }"
    >
        <div class="keys-input">
            <div class="keys" role="group" :aria-label="ariaName">
                <button
                    v-for="option in options"
                    :key="option.value"
                    type="button"
                    class="btn"
                    :class="option.value === modelValue ? 'btn-primary' : 'btn-secondary'"
                    :disabled="disabled"
                    :aria-pressed="option.value === modelValue"
                    @click="selectValue(option.value)"
                >{{ option.label }}</button>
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

//A few options of which one is picked, shown as keys that stay pressed
const emit = defineEmits(['update:modelValue']);
const props = defineProps({
    ...fieldProps,
    //The choices: { value, label }, the labels already translated
    options: {
        type: Array,
        required: true
    },
});

const { t } = useI18n();
const { errorId, valueProxy } = getInputUtils(props, emit);

const ariaName = computed(function () {
    return props.ariaLabel || (props.label ? t(props.label) : props.name);
});

function selectValue(value) {
    valueProxy.value = value;
}
</script>
