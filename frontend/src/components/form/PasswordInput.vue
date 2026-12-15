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
            <button
                class="btn-link p-0 dms-password-toggle"
                type="button"
                :disabled="disabled"
                :aria-pressed="showPassword ? 'true' : 'false'"
                @mousedown.prevent
                @click="togglePassword"
            >
                <i :class="showPassword ? 'fa-solid fa-eye-slash' : 'fa-solid fa-eye'"></i>
            </button>
            <input
                :id="goodId"
                :name="name"
                :type="inputType"

                :placeholder="placeholder"
                :disabled="disabled"

                v-bind="field"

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
import { Field } from 'vee-validate'
import { ref, computed } from 'vue'
import { fieldProps, getInputUtils } from './inputUtils.js'

const emit = defineEmits(['update:modelValue'])
const props = defineProps({ ...fieldProps })

const { goodId, errorId, valueProxy, showRequiredMark } = getInputUtils(props, emit)

const showPassword = ref(false)
const inputType = computed(() => (showPassword.value ? 'text' : 'password'))

function togglePassword() {
    if (props.disabled) {
        return
    }
    showPassword.value = !showPassword.value
}
</script>
