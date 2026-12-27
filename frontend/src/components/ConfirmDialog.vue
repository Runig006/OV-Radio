<template>
    <AppDialog v-model="isOpen" :title="title">
        <!-- The text, or what the slot puts instead: what is about to happen -->
        <slot>
            <p v-if="text !== null">{{ text }}</p>
        </slot>
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="isOpen = false">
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
//Whether it is open: v-model
const isOpen = defineModel({ type: Boolean, default: false });
const emit = defineEmits(['confirm']);

const { t } = useI18n();

</script>
