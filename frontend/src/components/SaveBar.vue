<template>
    <div class="save-bar" :class="{ lit: isLit || isAlwaysLit }">
        <p aria-live="polite">{{ text }}</p>
        <button
            v-if="cancelText !== null"
            type="button"
            class="btn btn-danger"
            :disabled="isCancelOff || isSaving"
            @click="emit('cancel')"
        >{{ cancelText }}</button>
        <button
            type="submit"
            class="btn btn-primary"
            :class="{ loading: isSaving }"
            :disabled="!isLit || isSaving"
        >{{ saveText }}</button>
    </div>
</template>

<script setup>
//The bar at the foot of a form: what changed, the cancel and the save; it is lit when there is something to save
const emit = defineEmits(['cancel']);

defineProps({
    //What the bar says, already translated
    text: { type: String, required: true },
    //There is something to save
    isLit: { type: Boolean, required: true },
    //The bar is drawn lit whatever the state, without enabling the save button
    isAlwaysLit: { type: Boolean, default: false },
    isSaving: { type: Boolean, default: false },
    //The text of the save button, already translated
    saveText: { type: String, required: true },
    //The text of the cancel button, already translated; null draws no cancel button
    cancelText: { type: String, default: null },
    isCancelOff: { type: Boolean, default: false },
});
</script>
