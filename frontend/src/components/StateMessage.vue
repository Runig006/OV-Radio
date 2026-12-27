<template>
    <div class="state-message" :class="{ 'is-inline': isInline, 'is-error': isError }">
        <i v-if="icon !== null" class="fa-solid" :class="'fa-' + icon" aria-hidden="true"></i>
        <p v-if="text !== null" class="text">{{ text }}</p>
        <slot></slot>
        <button
            v-if="canRetry"
            type="button"
            class="btn btn-primary"
            :class="{ loading: isBusy }"
            :disabled="isBusy"
            @click="emit('retry')"
        >
            {{ retryText ?? t('app.retry') }}
        </button>
    </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n';

//What shows where there is nothing to show, or where something failed: its text, and the key that tries again
defineProps({
    //Already translated; the default slot can add more
    text: {
        type: String,
        default: null
    },
    //A big Font Awesome icon over the text, without fa-
    icon: {
        type: String,
        default: null
    },
    canRetry: {
        type: Boolean,
        default: false
    },
    //null is the plain Retry
    retryText: {
        type: String,
        default: null
    },
    isBusy: {
        type: Boolean,
        default: false
    },
    isError: {
        type: Boolean,
        default: false
    },
    //In a sheet or a dialog it is one more line of it; on a page it is centered under the header
    isInline: {
        type: Boolean,
        default: false
    }
});
const emit = defineEmits(['retry']);

const { t } = useI18n();
</script>
