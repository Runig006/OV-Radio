<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('app.redownload.title', { count: openedIds.length }, openedIds.length)"
        @update:model-value="setOpen"
    >
        <p>{{ t('app.redownload.text') }}</p>

        <template #actions>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ t('app.redownload.cancel') }}
            </button>
            <button type="button" class="btn btn-primary" :class="{ loading: isSending }" :disabled="isSending" @click="sendSongs">
                <i class="fa-solid fa-cloud-arrow-down" aria-hidden="true"></i> {{ t('app.redownload.confirm') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';
import { redownloadSongs } from '../api/songs.js';
import { useToastStore } from '../stores/toasts.js';

const props = defineProps({
    //Whether it is open: v-model
    modelValue: {
        type: Boolean,
        default: false
    },
    //The ids of the songs to download again
    songIds: {
        type: Array,
        default: function () {
            return [];
        }
    }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const toasts = useToastStore();
//The ids the dialog was opened with: they stay if the selection changes meanwhile
const openedIds = ref([]);
const isSending = ref(false);

//The ids are taken again each time it opens
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        openedIds.value = [...props.songIds];
    }
});

function setOpen(value) {
    emit('update:modelValue', value);
}

//Queues the songs; the dialog closes and a toast says how many went and how many were skipped
async function sendSongs() {
    isSending.value = true;
    let answer;
    try {
        answer = await redownloadSongs(openedIds.value);
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isSending.value = false;
    }
    let text = t('app.redownload.queued', { count: answer.queued }, answer.queued);
    if (answer.skipped > 0) {
        text += ' ' + t('app.redownload.skipped', { count: answer.skipped }, answer.skipped);
    }
    toasts.showSuccess(text);
    setOpen(false);
}
</script>
