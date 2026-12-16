<template>
  <Field :name="name" v-model="selectedProxy" :rules="rules" :label="customValidationTexts?.fieldLabel || label || name" v-slot="{ field, errors }">
    <div
      :id="goodId"
      :aria-invalid="errors.length > 0 ? 'true' : 'false'"
      :aria-describedby="errors.length > 0 ? errorId : undefined"
      class="dms-input-wrapper-radios"
      :class="[{ invalid: errors.length > 0, inline, justify, [`label-${labelPosition}`]: true }, style?.classes]"
    >
        <label v-if="label" :for="goodId" :class="style?.labelClasses">
            <span v-html="$t(label)"></span>
            <span v-if="showRequiredMark" class="dms-required-asterisk">*</span>
        </label>
        <div role="radiogroup" :class="style?.collectionClasses">
            <div
                class="dms-input-wrapper-toggle"
                v-for="option in normalizedOptions"
                :key="option.id"
                :class="[{ inline: optionInline, justify: justify && !inline }, `label-${optionLabelPosition}`, style?.optionClasses]"
            >
                <label :for="option.id" v-html="option.label ? $t(option.label) : ''" :class="style?.labelOptionClasses"> </label>
                <input
                    :id="option.id"
                    :name="name"
                    type="radio"
                    v-bind="field"
                    class="dms-input"
                    :class="[{ disabled: disabled || option.disabled, invalid: errors.length > 0 }, style?.inputClasses]"
                    :disabled="disabled || option.disabled"
                    :value="option.value"
                    :checked="isChecked(option)"
                    :aria-checked="String(isChecked(option))"
                    @change="() => (selectedProxy = option.value)"
                />
            </div>
        </div>

        <div class="invalid-feedback" v-if="errors.length" :id="errorId" aria-live="polite">
            <p v-for="(err, i) in errors" :key="i">{{ err }}</p>
        </div>
    </div>
  </Field>
</template>

<script setup>
import { computed } from 'vue'
import { Field } from 'vee-validate'
import { fieldProps, getInputUtils } from './shareThings.js'
import {slugify} from '@doubledot/dmsc/js/utils.js'

const emit = defineEmits(['update:modelValue'])

const props = defineProps({
    ...fieldProps,
    options: {
        type: Array,
        required: true
    },
    valueBy: {
        type: String,
        default: 'value'
    },
    textBy: {
        type: String,
        default: 'label'
    },
    disabledBy: {
        type: String,
        default: 'disabled'
    },
    // true -> v-model holds the primitive value (valueBy)
    // false -> v-model holds the full option object
    simpleValue: {
        type: Boolean,
        default: true
    },
    labelPosition: {
        type: String,
        default: 'start',
        validator: v => ['start', 'end'].includes(v)
    },
    optionLabelPosition: {
        type: String,
        default: 'start',
        validator: v => ['start', 'end'].includes(v)
    },
    inline: {
        type: Boolean,
        default: false
    },
    optionInline: {
        type: Boolean,
        default: false
    },
    justify: {
        type: Boolean,
        default: true
    }
})

const { goodId, errorId, showRequiredMark } = getInputUtils(props)

const normalizedOptions = computed(() => {
    return props.options.map(option => {
        if (typeof option === 'object' && option !== null) {
            const v = option[props.valueBy]
            const t = option[props.textBy]
            return {
                id: `${goodId.value}-${slugify(v)}`,
                value: v,
                label: t,
                disabled: !!option[props.disabledBy],
                original: option,
            }
        } else {
            return {
                id: `${goodId.value}-${slugify(option)}`,
                value: option,
                label: option,
                disabled: false,
                original: option,
            }
        }
    })
})

const selectedProxy = computed({
    get: () => {
        if (props.simpleValue) {
            return props.modelValue
        }
        if (props.modelValue && typeof props.modelValue === 'object') {
            return props.modelValue[props.valueBy]
        }
        return undefined
    },
    set: (val) => {
        if (props.simpleValue) {
            emit('update:modelValue', val);
            return
        }else{
            const object = normalizedOptions.value.find(o => o.value === val)
            emit('update:modelValue', object ? object.original : null)
        }
    }
})

const isChecked = (option) => {
    if (props.simpleValue) {
        return props.modelValue === option.value;
    }
    if (props.modelValue && typeof props.modelValue === 'object') {
        return props.modelValue[props.valueBy] === option.value;
    }
    return false
}
</script>
