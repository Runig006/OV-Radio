<template>
    <dialog ref="dialog" class="app-dialog" :aria-label="title" @close="onClose">
        <h2 class="title">{{ title }}</h2>
        <div class="body">
            <slot></slot>
        </div>
        <div class="actions">
            <slot name="actions"></slot>
        </div>
    </dialog>
</template>

<script setup>
import { onMounted, ref, watch } from 'vue';

//A native dialog: the browser traps the focus and Escape closes it; the parent gets that as modelValue false
const props = defineProps({
    //Whether it is open: v-model
    modelValue: { type: Boolean, default: false },
    //The heading, already translated by the parent
    title: { type: String, required: true }
});
const emit = defineEmits(['update:modelValue']);
const dialog = ref(null);

onMounted(syncOpen);
watch(function () {
    return props.modelValue;
}, syncOpen);

function syncOpen() {
    if (props.modelValue && !dialog.value.open) {
        dialog.value.showModal();
    } else if (!props.modelValue && dialog.value.open) {
        dialog.value.close();
    }
}

//Escape, or close() from anywhere: the parent learns it is closed, which is a cancel
function onClose() {
    emit('update:modelValue', false);
}
</script>
