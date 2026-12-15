<template>
    <Field
        :name="name"
        v-model="checkedProxy"
        :rules="rules"
        :label="customValidationTexts?.fieldLabel || label || name"
        v-slot="{ field, errors }"
    >
        <div class="dms-input-wrapper-toggle" :class="[style?.classes, `label-${labelPosition}`, { inline, justify }]">
            <label v-if="label" :for="goodId" :class="style?.labelClasses">
                <span v-html="$t(label)"></span>
                <span v-if="showRequiredMark" class="dms-required-asterisk">*</span>
            </label>
            <input 
                :id="goodId" 
                :name="name" 

                type="checkbox" 
                
                v-bind="field"

                :disabled="disabled"
                
                :checked="isChecked"
                :data-text="isChecked ? $t('actions.yes') : $t('actions.no')"
                class="dms-input"
                :class="[{ 
                    disabled: disabled, 
                    invalid: errors && errors.length > 0, 
                    switch: isSwitch
                }, style?.inputClasses]"

                :aria-label="ariaLabel || (label ? $t(label) : name)"
                :aria-invalid="errors.length > 0 ? 'true' : 'false'"
                :aria-describedby="errors.length > 0 ? errorId : undefined"
                :role="isSwitch ? 'switch' : 'checkbox'"
                :aria-checked="String(isChecked)" 
                
                @change="e => (checkedProxy = e.target.checked)"
                @input="e => field.onInput(e)"
                @blur="field.onBlur"
                />
        </div>
        <div class="invalid-feedback" v-if="errors.length" :id="errorId" aria-live="polite">
            <p v-for="(err, i) in errors" :key="i">{{ err }}</p>
        </div>
    </Field>
</template>

<script setup>
import { Field } from 'vee-validate'
import { fieldProps, getInputUtils } from './inputUtils.js'
import { computed } from 'vue';

const emit = defineEmits(['update:modelValue']);
const props = defineProps({
    ...fieldProps,
    checkedValue: {
        default: true
    },
    unCheckedValue: {
        default: false
    },
    switch: {
        type: Boolean,
        default: false
    },
    labelPosition: {
        type: String,
        default: 'start',
        validator: v => ['start', 'end'].includes(v)
    },
    inline: {
        type: Boolean,
        default: false
    },
    justify: {
        type: Boolean,
        default: false
    },
});
const { goodId, errorId, showRequiredMark } = getInputUtils(props);
const isSwitch = computed(() => props.switch)

const isChecked = computed(() => props.modelValue === props.checkedValue)
const checkedProxy = computed({
  get: () => props.modelValue === props.checkedValue,
  set: (b) => emit('update:modelValue', b ? props.checkedValue : props.unCheckedValue),
})
</script>
