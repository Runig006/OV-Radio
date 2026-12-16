<template>
    <template v-if="options.type === 'select'">
        <SelectInput v-model="model" v-bind="{ ...optionsBind }" />
    </template>
    <template v-else-if="options.type === 'checkbox'">
        <CheckboxInput v-model="model" v-bind="{ ...optionsBind }" />
    </template>
    <template v-else-if="options.type === 'radios'">
        <RadiosInput v-model="model" v-bind="{ ...optionsBind }" />
    </template>
    <template v-else-if="options.type === 'number'">
        <NumberInput v-model="model" v-bind="{ ...optionsBind }" />
    </template>
    <template v-else-if="options.type === 'textarea'">
        <TextareaInput v-model="model" v-bind="{ ...optionsBind }" />
    </template>
    <template v-else-if="options.type === 'color'">
        <colorInput v-model="model" v-bind="{ ...optionsBind }" />
    </template>
    <template v-else-if="options.type === 'password'">
        <PasswordInput v-model="model" v-bind="{ ...optionsBind }" />
    </template>
    <template v-else>
        <GeneralInput v-model="model" v-bind="{ ...optionsBind }" />
    </template>
</template>

<script setup>
import GeneralInput from './inputs/generalInput.vue'
import SelectInput from './inputs/selectInput.vue'
import CheckboxInput from './inputs/checkBoxInput.vue'
import RadiosInput from './inputs/radiosInput.vue'
import NumberInput from './inputs/numberInput.vue'
import TextareaInput from './inputs/textareaInput.vue'
import colorInput from './inputs/colorInput.vue'
import PasswordInput from './inputs/passwordInput.vue'

import { computed } from 'vue'

const props = defineProps({
    modelValue: { required: true },
    options: { type: Object, required: true },
})
const emit = defineEmits(['update:dmsField', 'update:modelValue'])

const model = computed({
    get: () => props.modelValue,
    set: (val) => {
        emit('update:dmsField', { name: props.options.computedKey, value: val })
        emit('update:modelValue', val)
    }
})

const optionsBind = computed(() => {
    const { computedKey, ...rest } = props.options || {};
    rest.name = computedKey;
    return rest
})
</script>
