<template>
    <div class="dial-slider" :class="{ disabled: disabled }">
        <output v-if="startText !== null">{{ startText }}</output>
        <input
            :id="inputId"
            type="range"
            :min="min"
            :max="max"
            :step="step"
            :value="modelValue"
            :disabled="disabled"
            :aria-label="ariaLabel"
            :aria-invalid="invalid ? 'true' : 'false'"
            :style="{ '--dial-fill': fillPercent + '%' }"
            @input="onInput"
            @change="onChange"
            @blur="emit('blur')"
        >
        <output v-if="endText !== null">{{ endText }}</output>
    </div>
</template>

<script setup>
import { computed } from 'vue';

//The dial of the app: a black slot with the ticks of a scale, the track lit up to a lit thumb, and a text on each side
//if they are given. It is the only slider: the seek of a song and the number inputs use it
const props = defineProps({
    //The value: v-model, it follows while it is dragged
    modelValue: {
        type: Number,
        default: 0
    },
    min: {
        type: Number,
        default: 0
    },
    max: {
        type: Number,
        required: true
    },
    step: {
        type: Number,
        default: 1
    },
    disabled: {
        type: Boolean,
        default: false
    },
    ariaLabel: {
        type: String,
        default: undefined
    },
    //What it shows before and after the slot, e.g. the position and the length of a song; null shows nothing
    startText: {
        type: String,
        default: null
    },
    endText: {
        type: String,
        default: null
    },
    //For a form field: the id its label points to, and whether its value has an error
    inputId: {
        type: String,
        default: undefined
    },
    invalid: {
        type: Boolean,
        default: false
    }
});
//change is the release, with the value it was left at
const emit = defineEmits(['update:modelValue', 'change', 'blur']);

//How much of the track is lit; an empty range, a song without a length yet, has none
const fillPercent = computed(function () {
    const range = props.max - props.min;
    if (!(range > 0)) {
        return 0;
    }
    const part = (props.modelValue - props.min) / range;
    return Math.min(Math.max(part, 0), 1) * 100;
});

function onInput(event) {
    emit('update:modelValue', Number(event.target.value));
}

function onChange(event) {
    emit('change', Number(event.target.value));
}
</script>
