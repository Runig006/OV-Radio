<template>
    <div ref="stack" class="toast-stack" popover="manual" aria-live="polite">
        <div
            v-for="toast in toasts.toasts"
            :key="toast.id"
            class="notice toast"
            :class="{ 'is-success': toast.isSuccess }"
            role="status"
            @animationend="onAnimationEnd($event, toast.id)"
        >
            <span class="lcd-tag" :class="{ bad: !toast.isSuccess }">
                {{ toast.isSuccess ? t('app.form.done') : t('app.form.failed') }}
            </span>
            <span class="toast-text">{{ toast.text }}</span>
            <button
                type="button"
                class="btn btn-secondary btn-icon toast-close"
                :title="t('app.toast.close')"
                :aria-label="t('app.toast.close')"
                @click="toasts.dismissToast(toast.id)"
            >
                <i class="fa-solid fa-xmark" aria-hidden="true"></i>
            </button>
        </div>
    </div>
</template>

<script setup>
import { nextTick, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useToastStore } from '../stores/toasts.js';

//The animation that takes a toast away; when it ends the toast goes from the store
const LEAVE_ANIMATION = 'toast-out';

const { t } = useI18n();
const toasts = useToastStore();
const stack = ref(null);

//The stack is a popover: it lives in the top layer, so it is seen over an open dialog too. With a dialog open it is
//shown again on a new toast, so it goes over a dialog opened after it (that starts the animations of the old toasts
//again)
watch(function () {
    return toasts.toasts.length;
}, function (count, oldCount) {
    nextTick(function () {
        syncShown(count, oldCount);
    });
});

function syncShown(count, oldCount) {
    const element = stack.value;
    if (element === null) {
        return;
    }
    if (count === 0) {
        if (element.matches(':popover-open')) {
            element.hidePopover();
        }
        return;
    }
    if (count > oldCount && element.matches(':popover-open') && document.querySelector('dialog[open]') !== null) {
        element.hidePopover();
    }
    if (!element.matches(':popover-open')) {
        element.showPopover();
    }
}

//Only the leaving animation of the toast itself, not one of something inside it
function onAnimationEnd(event, toastId) {
    if (event.target === event.currentTarget && event.animationName === LEAVE_ANIMATION) {
        toasts.dismissToast(toastId);
    }
}
</script>
