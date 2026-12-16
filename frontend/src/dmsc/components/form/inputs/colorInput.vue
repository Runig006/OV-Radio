<template>
  <Field :name="name" v-model="valueProxy" :rules="rules" :label="customValidationTexts?.fieldLabel || label || name" v-slot="{ field, errors }">
    <div class="dms-input-wrapper" :class="style?.classes">
        <label v-if="label" :for="goodId" :class="style?.labelClasses">
            <span v-html="$t(label)"></span>
            <span v-if="showRequiredMark" class="dms-required-asterisk">*</span>
        </label>
        <button
            class="dms-color-swatch"
            type="button"
            :style="{ '--swatch': normalized || '#000000' }"
            :disabled="disabled"
            @click="openPicker"
        />
        <input
            :id="goodId"
            :name="name"
            type="text"

            :placeholder="placeholder"
            :disabled="disabled"

            v-bind="field"
            @blur="commit(field)"
            @keydown.enter.prevent="commit(field)"

            class="dms-input"
            :class="[{ 
                disabled, 
                invalid: errors && errors.length > 0 
            }, style?.inputClasses]"

            :aria-label="ariaLabel || (label ? $t(label) : name)"
            :aria-invalid="errors.length > 0 ? 'true' : 'false'"
        />
        <input
            ref="native"
            class="opacity-0"
            type="color"
            :value="normalized || '#000000'"
            :disabled="disabled"
            @input="onNative($event.target.value)"
            aria-hidden="true"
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
import { ref, computed, watch } from 'vue'
import { fieldProps, getInputUtils } from './shareThings.js'

const emit = defineEmits(['update:modelValue'])
const props = defineProps({
  ...fieldProps,
})

const { goodId, errorId, valueProxy, showRequiredMark } = getInputUtils(props, emit)

const native = ref(null)

const toHex6 = (v) => {
    if (!v) {
        return ''
    }
    let s = String(v).trim().toLowerCase()
    if (s.startsWith('#')) {
        s = s.slice(1)
    }
    if (/^[0-9a-f]{3}$/.test(s)) {
        s = s.split('').map(c => c + c).join('')
    }
    if (/^[0-9a-f]{6}$/.test(s)) {
        return `#${s}`
    }
    return ''
}

const normalized = computed(() => toHex6(valueProxy.value))

function onNative(val) {
    valueProxy.value = val
}

function openPicker() {
    native.value && native.value.click();
}
</script>

