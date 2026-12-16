<template>
    <Field :name="name" v-model="valueProxy" :rules="rules" :label="customValidationTexts?.fieldLabel || label || name" v-slot="{ field, errors }">
        <div class="dms-input-wrapper" :class="[style?.classes ]">
            <label v-if="label" :for="goodId" :class="style?.labelClasses">
                <span v-html="$t(label)"></span>
                <span v-if="showRequiredMark" class="dms-required-asterisk">*</span>
            </label>
            <textarea
                :id="goodId" 
                :name="name"

                :placeholder="placeholder"
                :disabled="disabled"

                v-bind="field"
                
                :rows="rows"

                class="dms-input"
                :class="[{
                    disabled: disabled, 
                    invalid: errors && errors.length > 0,
                    'text-area': mono
                },style?.inputClasses]"

                :spellcheck="mono ? false : undefined"
                :autocomplete="mono ? 'off' : undefined"
                :wrap="mono ? 'off' : undefined"

                :aria-label="ariaLabel || (label ? $t(label) : name)"
                :aria-invalid="errors.length > 0 ? 'true' : 'false'"
            ></textarea>
            <label v-if="label && !mono" :for="goodId" class="dms-floating-label" :class="style?.labelClasses">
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
import { Field } from 'vee-validate';
import { fieldProps, getInputUtils } from './shareThings.js'

const emit = defineEmits(['update:modelValue']);
const props = defineProps({
    ...fieldProps,
    rows: {
        type: Number,
        default: 6,
        required: false,
    },
    //Port from OV-Radio: a file pasted as text (cookies.txt and the like): monospaced, no spell check, long lines scroll
    mono: {
        type: Boolean,
        default: false,
    },
})
const { goodId, errorId, valueProxy, showRequiredMark } = getInputUtils(props, emit);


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
