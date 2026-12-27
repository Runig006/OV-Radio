<template>
    <div class="tabs" role="tablist" :aria-label="label">
        <button
            v-for="option in options"
            :key="option.value"
            type="button"
            role="tab"
            class="tab"
            :class="[option.className ?? null, { current: option.value === modelValue }]"
            :aria-selected="option.value === modelValue ? 'true' : 'false'"
            @click="emit('update:modelValue', option.value)"
        >
            {{ option.label }}
        </button>
    </div>
</template>

<script setup>
//A row of tabs, one per option ({ value, label, className? }); v-model is the value of the one shown
defineProps({
    modelValue: {
        type: String,
        required: true
    },
    options: {
        type: Array,
        required: true
    },
    //What the tabs choose, for the screen readers
    label: {
        type: String,
        default: null
    }
});
const emit = defineEmits(['update:modelValue']);
</script>
