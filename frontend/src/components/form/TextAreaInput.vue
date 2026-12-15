<template>
    <Field
        :name="name"
        v-model="valueProxy"
        :rules="rules"
        :label="customValidationTexts?.fieldLabel || label || name"
        v-slot="{ field, errors }"
    >
        <div class="dms-input-wrapper" :class="style?.classes">
            <label v-if="label" :for="goodId" :class="style?.labelClasses">
                <span v-html="$t(label)"></span>
                <span v-if="showRequiredMark" class="dms-required-asterisk">*</span>
            </label>
            <textarea
                :id="goodId"
                :name="name"
                :rows="rows"
                :placeholder="placeholder"
                :disabled="disabled"

                v-bind="field"

                class="dms-input text-area"
                :class="[{
                        disabled: disabled,
                        invalid: errors && errors.length > 0
                    },style?.inputClasses]"

                spellcheck="false"
                autocomplete="off"
                wrap="off"
                :aria-label="ariaLabel || (label ? $t(label) : name)"
                :aria-invalid="errors.length > 0 ? 'true' : 'false'"
            ></textarea>

            <div class="invalid-feedback" v-if="errors.length" :id="errorId" aria-live="polite">
                <p v-for="(err, i) in errors" :key="i">{{ err }}</p>
            </div>
        </div>
    </Field>
</template>

<script setup>
import { Field } from 'vee-validate'
import { fieldProps, getInputUtils } from './inputUtils.js'

//A file pasted as text, cookies.txt and the like: monospaced, no spell check, long lines scroll
const emit = defineEmits(['update:modelValue'])
const props = defineProps({ ...fieldProps,
    rows: {
        type: Number,
        default: 6
    }
});

const { goodId, errorId, valueProxy, showRequiredMark } = getInputUtils(props, emit)
</script>

<style scoped>
.text-area {
    width: 100%;
    height: auto;
    min-height: 8em;
    resize: vertical;
    font-family: ui-monospace, monospace;
    font-size: 0.8em;
    white-space: pre;
    overflow-x: auto;
}
</style>
