<template>
    <AppDialog :model-value="modelValue" :title="title" @update:model-value="setOpen">
        <!-- The text, or what the slot puts instead: what is about to happen -->
        <slot>
            <p v-if="text !== null">{{ text }}</p>
        </slot>
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ cancelText ?? t('app.confirm.cancel') }}
            </button>
            <button
                type="button"
                class="btn"
                :class="[isDanger ? 'btn-danger' : 'btn-primary', { loading: isBusy }]"
                :disabled="isBusy || disabled"
                @click="emit('confirm')"
            >
                <i v-if="icon !== null" class="fa-solid" :class="'fa-' + icon" aria-hidden="true"></i>
                {{ confirmText }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';

//The dialog that asks before doing something: its text, a cancel and the key that does it. It does not close by
//itself on confirm: the parent closes it when the work is done, and keeps it busy meanwhile
defineProps({
    //Whether it is open: v-model
    modelValue: {
        type: Boolean,
        default: false
    },
    title: {
        type: String,
        required: true
    },
    //What it says; the default slot can put something else
    text: {
        type: String,
        default: null
    },
    confirmText: {
        type: String,
        required: true
    },
    //null is the plain Cancel
    cancelText: {
        type: String,
        default: null
    },
    //The Font Awesome icon of the confirm key, without fa-
    icon: {
        type: String,
        default: null
    },
    isBusy: {
        type: Boolean,
        default: false
    },
    //Red for what cannot be undone; a merge or a plain change is the primary key
    isDanger: {
        type: Boolean,
        default: true
    },
    disabled: {
        type: Boolean,
        default: false
    }
});
const emit = defineEmits(['update:modelValue', 'confirm']);

const { t } = useI18n();

function setOpen(value) {
    emit('update:modelValue', value);
}
</script>
