<template>
    <div class="field-row" :class="{ wide }">
        <div class="text">
            <label v-if="name !== null" class="name" :for="inputId">{{ $t(label) }}</label>
            <span v-else class="name">{{ $t(label) }}</span>
            <p v-if="hint !== null" class="help">{{ $t(hint) }}</p>
            <slot name="note"></slot>
        </div>
        <div class="control">
            <slot></slot>
        </div>
    </div>
</template>

<script setup>
import { computed } from 'vue';
import { slugify } from '../../utils.js';

//One row of a sheet: the label and its hint on the left, the control on the right
const props = defineProps({
    //The i18n key of the label
    label: { type: String, required: true },
    //The i18n key of the short text under the label
    hint: { type: String, default: null },
    //The name of the input in the row, so the label points at its id
    name: { type: String, default: null },
    //The control takes the room left
    wide: { type: Boolean, default: false },
});

//The id every input gives itself
const inputId = computed(function () {
    return slugify(props.name);
});
</script>
