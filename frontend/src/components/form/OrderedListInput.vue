<template>
    <Field
        :name="name"
        v-model="valueProxy"
        :rules="rules"
        :label="customValidationTexts?.fieldLabel || label || name"
        v-slot="{ errors }"
    >
        <div class="ordered-input">
            <ul class="spines">
                <li
                    v-for="(entry, index) in entries"
                    :key="entry.value"
                    class="spine"
                    :class="'ov-shell-' + (index % 8)"
                >
                    <span class="lcd-tag">{{ index + 1 }}</span>
                    <span class="label">
                        <span class="title">{{ entry.label }}</span>
                    </span>
                    <button
                        type="button"
                        class="btn btn-secondary btn-icon"
                        :disabled="disabled || index === 0"
                        :aria-label="$t('actions.moveUp') + ' ' + entry.label"
                        @click="moveUp(index)"
                    >
                        <i class="fa-solid fa-arrow-up" aria-hidden="true"></i>
                    </button>
                    <button
                        type="button"
                        class="btn btn-secondary btn-icon"
                        :disabled="disabled || index === entries.length - 1"
                        :aria-label="$t('actions.moveDown') + ' ' + entry.label"
                        @click="moveDown(index)"
                    >
                        <i class="fa-solid fa-arrow-down" aria-hidden="true"></i>
                    </button>
                    <button
                        v-if="!fixed"
                        type="button"
                        class="btn btn-danger btn-icon"
                        :disabled="disabled"
                        :aria-label="$t('actions.remove') + ' ' + entry.label"
                        @click="removeAt(index)"
                    >
                        <i class="fa-solid fa-xmark" aria-hidden="true"></i>
                    </button>
                </li>
            </ul>

            <SelectInput
                v-if="!fixed"
                :id="goodId"
                :name="'add-' + name"
                :model-value="null"
                :options="availableOptions"
                :placeholder="$t(addText)"
                :aria-label="$t(addText)"
                :disabled="disabled"
                @update:model-value="addValue"
            />

            <div class="invalid-feedback" v-if="errors.length" :id="errorId" aria-live="polite">
                <p v-for="(err, i) in errors" :key="i">{{ err }}</p>
            </div>
        </div>
    </Field>
</template>

<script setup>
import { computed } from 'vue';
import { Field } from 'vee-validate';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import { fieldProps, getInputUtils } from './inputUtils.js'

//A list in an order that is kept: each item moves up or down, is removed, and new ones are added at the end
const emit = defineEmits(['update:modelValue']);
const props = defineProps({
    ...fieldProps,
    //The choices: { value, label }, the labels already translated
    options: {
        type: Array,
        required: true
    },
    //The i18n key of the first, empty option of the select that adds one
    addText: {
        type: String,
        default: null
    },
    //Every option is always in the list: only the order changes, nothing is removed or added
    fixed: {
        type: Boolean,
        default: false
    },
});

const { goodId, errorId, valueProxy } = getInputUtils(props, emit);

//The items in their order: the value with the label of its option; a fixed list adds the options it lacks at the end
const entries = computed(function () {
    const list = [];
    for (const value of valueProxy.value) {
        list.push({ value: value, label: labelOf(value) });
    }
    if (props.fixed) {
        for (const option of availableOptions.value) {
            list.push({ value: option.value, label: option.label });
        }
    }
    return list;
});

//The options not in the list yet, in their order
const availableOptions = computed(function () {
    return props.options.filter(function (option) {
        return !valueProxy.value.includes(option.value);
    });
});

function labelOf(value) {
    const option = props.options.find(function (candidate) {
        return candidate.value === value;
    });
    return option.label;
}

function moveUp(index) {
    swap(index - 1, index);
}

function moveDown(index) {
    swap(index, index + 1);
}

//Always a new array: the one given in modelValue is not changed
function swap(first, second) {
    const next = entries.value.map(function (entry) {
        return entry.value;
    });
    const held = next[first];
    next[first] = next[second];
    next[second] = held;
    valueProxy.value = next;
}

function removeAt(index) {
    valueProxy.value = valueProxy.value.filter(function (value, position) {
        return position !== index;
    });
}

//The option picked goes at the end of the list; the select stays on its placeholder
function addValue(value) {
    if (value === null) {
        return;
    }
    valueProxy.value = [...valueProxy.value, value];
}
</script>
