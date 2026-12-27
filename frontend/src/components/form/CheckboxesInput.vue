<template>
    <FieldRow :label="label" :hint="hint">
        <div class="checkboxes-input" role="group" :aria-label="t(label)">
            <div v-for="option in options" :key="option.value" class="dms-input-wrapper-toggle inline label-end">
                <label :for="optionId(option)">{{ option.label }}</label>
                <input
                    :id="optionId(option)"
                    type="checkbox"
                    class="dms-input"
                    :name="name"
                    :value="option.value"
                    :checked="isChecked(option)"
                    @change="toggleOption(option, $event.target.checked)"
                />
            </div>
        </div>
    </FieldRow>
</template>

<script setup>
import { useI18n } from 'vue-i18n';
import FieldRow from './FieldRow.vue';
import { slugify } from '../../utils.js';

//A setting that holds several of its choices: a checkbox per choice, the value the checked ones in the order of the
//choices
defineOptions({ inheritAttrs: false });

const emit = defineEmits(['update:modelValue']);
const props = defineProps({
    modelValue: {
        type: Array,
        default: function () {
            return [];
        }
    },
    name: { type: String, required: true },
    //The i18n keys of the label and of its hint
    label: { type: String, required: true },
    hint: { type: String, default: null },
    //The choices as [{value, label}], the label already translated
    options: { type: Array, required: true },
});

const { t } = useI18n();

function optionId(option) {
    return slugify(props.name + '-' + option.value);
}

function isChecked(option) {
    return (props.modelValue ?? []).includes(option.value);
}

function toggleOption(option, isOn) {
    const values = [];
    for (const choice of props.options) {
        const wasOn = isChecked(choice);
        if (choice.value === option.value ? isOn : wasOn) {
            values.push(choice.value);
        }
    }
    emit('update:modelValue', values);
}
</script>
