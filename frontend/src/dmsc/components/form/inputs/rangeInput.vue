<template>
    <Field :name="name" v-model="valueProxy" :rules="rules" :label="customValidationTexts?.fieldLabel || label || name" v-slot="{ field, errors }">
        <div class="dms-input-wrapper" :class="style?.classes">
            <label v-if="label" :for="goodId" :class="style?.labelClasses">
                <span v-html="$t(label)"></span>
                <span v-if="showRequiredMark" class="dms-required-asterisk">*</span>
            </label>
            <input 
                :id="goodId" 
                :name="name" 

                type="range"
                :disabled="disabled" 

                class="dms-input" 


                v-bind="field" 

                :min="min" 
                :max="max" 
                :step="step"

                :aria-label="ariaLabel || (label ? $t(label) : name)" 
                :aria-valuemin="min" 
                :aria-valuemax="max"
                :aria-valuenow="Number(field.value)"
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
import { Field } from 'vee-validate'
import { fieldProps, getInputUtils } from './shareThings.js'

const emit = defineEmits(['update:modelValue'])
const props = defineProps({
    ...fieldProps,
    min: { type: [Number, String], default: 0 },
    max: { type: [Number, String], default: 100 },
    step: {type: [Number, String], default: 1 }
})

const { goodId, errorId, valueProxy, showRequiredMark } = getInputUtils(props, emit)
</script>
