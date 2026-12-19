<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('app.redownload.title', { count: openedIds.length }, openedIds.length)"
        @update:model-value="setOpen"
    >
        <p>{{ t('app.redownload.text') }}</p>
        <p v-if="loadError !== null" class="problem">
            {{ getApiErrorText(loadError) }}
        </p>
        <p v-else-if="isLoading" class="message">{{ t('app.redownload.loading') }}</p>
        <p v-else-if="downloads.length === 0" class="message">{{ t('app.redownload.none') }}</p>
        <div v-else class="redownload-options" role="radiogroup" :aria-label="t('app.redownload.text')">
            <div v-for="download in downloads" :key="download.module" class="dms-input-wrapper-toggle inline label-end">
                <label :for="optionId(download)">
                    {{ t('app.redownload.from', { module: download.module, count: download.count, total: openedIds.length }) }}
                </label>
                <input
                    :id="optionId(download)"
                    v-model="pickedModule"
                    type="radio"
                    class="dms-input"
                    name="redownload-module"
                    :value="download.module"
                    :disabled="isSending || answer !== null"
                />
            </div>
        </div>
        <p v-if="answer !== null" class="message">
            {{ t('app.redownload.queued', { count: answer.queued }, answer.queued) }}
            <template v-if="answer.skipped > 0">
                {{ t('app.redownload.skipped', { count: answer.skipped }, answer.skipped) }}
            </template>
        </p>
        <p v-if="sendError !== null" class="problem">
            {{ getApiErrorText(sendError) }}
        </p>

        <template #actions>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ answer === null ? t('app.redownload.cancel') : t('app.redownload.close') }}
            </button>
            <button
                v-if="answer === null"
                type="button"
                class="btn btn-primary"
                :class="{ loading: isSending }"
                :disabled="isLoading || isSending || pickedModule === null"
                @click="sendSongs"
            >
                <i class="fa-solid fa-cloud-arrow-down" aria-hidden="true"></i> {{ t('app.redownload.confirm') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';
import { listSongDownloads, redownloadSongs } from '../api/songs.js';
import { getApiErrorText } from '../errorTexts.js';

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
//The ids the dialog was opened with: they stay if the selection changes meanwhile
const openedIds = ref([]);
//The modules that can download some of the songs, as the backend lists them; the one picked among them
const downloads = ref([]);
const pickedModule = ref(null);
const isLoading = ref(false);
const loadError = ref(null);
const isSending = ref(false);
const sendError = ref(null);
//What the backend answered once the songs went: {queued, skipped}
const answer = ref(null);

//The form starts again each time it opens
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        openedIds.value = [...props.songIds];
        start();
    }
});

function setOpen(value) {
    emit('update:modelValue', value);
}

function optionId(download) {
    return 'redownload-module-' + download.module;
}

//Clears the form and reads the modules; the only one is picked already
async function start() {
    downloads.value = [];
    pickedModule.value = null;
    sendError.value = null;
    answer.value = null;
    isLoading.value = true;
    loadError.value = null;
    try {
        downloads.value = await listSongDownloads(openedIds.value);
    } catch (error) {
        loadError.value = error;
        return;
    } finally {
        isLoading.value = false;
    }
    if (downloads.value.length === 1) {
        pickedModule.value = downloads.value[0].module;
    }
}

//Queues the songs with the picked module; the dialog stays to say how many went and how many were skipped
async function sendSongs() {
    isSending.value = true;
    sendError.value = null;
    try {
        answer.value = await redownloadSongs(openedIds.value, pickedModule.value);
    } catch (error) {
        sendError.value = error;
    } finally {
        isSending.value = false;
    }
}
</script>
