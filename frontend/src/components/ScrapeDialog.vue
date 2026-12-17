<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('app.selection.scrapeTitle', { count: openedCount }, openedCount)"
        class="scrape-dialog"
        @update:model-value="setOpen"
    >
        <p v-if="loadError !== null" class="problem">
            {{ getApiErrorText(loadError) }}
        </p>
        <p v-else-if="isLoading" class="message">{{ t('app.selection.scrapeLoading') }}</p>
        <p v-else-if="modules.length === 0" class="message">{{ t('app.selection.scrapeNoModules') }}</p>
        <template v-else>
            <p>{{ t('app.selection.scrapeText') }}</p>
            <label v-for="entry in modules" :key="entry.name" class="choice">
                <input
                    type="checkbox"
                    :checked="isChecked(entry.name)"
                    :disabled="isSending"
                    @change="toggleModule(entry.name)"
                >
                {{ entry.name }}
            </label>
        </template>
        <p v-if="sendError !== null" class="problem">
            {{ getApiErrorText(sendError) }}
        </p>

        <template #actions>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ t('app.selection.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-primary"
                :class="{ loading: isSending }"
                :disabled="isLoading || isSending || checked.length === 0"
                @click="sendSongs"
            >
                <i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i> {{ t('app.selection.confirmScrape') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';
import { getModules } from '../api/modules.js';
import { scrapeSongs } from '../api/songs.js';
import { useSongSelectionStore } from '../stores/songSelection.js';
import { getApiErrorText } from '../errorTexts.js';

const props = defineProps({
    //Whether it is open: v-model
    modelValue: {
        type: Boolean,
        default: false
    },
    //The ids of the selected songs
    songIds: {
        type: Array,
        default: function () {
            return [];
        }
    }
});
const emit = defineEmits(['update:modelValue', 'sent']);

const { t } = useI18n();
const selection = useSongSelectionStore();
//The metadata modules that are on, in the order the backend lists them
const modules = ref([]);
//The names of the modules that will run, in the order of modules
const checked = ref([]);
const isLoading = ref(false);
const loadError = ref(null);
const isSending = ref(false);
const sendError = ref(null);
//How many songs the dialog was opened with: the title keeps it after the selection clears
const openedCount = ref(0);

//The form starts again each time it opens
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        //Keeps the count the dialog opened with
        openedCount.value = props.songIds.length;
        start();
    }
});

function setOpen(value) {
    emit('update:modelValue', value);
}

//Clears the form and loads the modules
function start() {
    modules.value = [];
    checked.value = [];
    sendError.value = null;
    loadModules();
}

//Only the modules that are on and do metadata: all of them checked to begin with
async function loadModules() {
    isLoading.value = true;
    loadError.value = null;
    try {
        const found = await getModules();
        const listed = [];
        const names = [];
        for (const entry of found) {
            if (entry.is_enabled && entry.capabilities.includes('meta')) {
                listed.push(entry);
                names.push(entry.name);
            }
        }
        modules.value = listed;
        checked.value = names;
    } catch (error) {
        loadError.value = error;
    } finally {
        isLoading.value = false;
    }
}

function isChecked(name) {
    return checked.value.includes(name);
}

//Flips one module and keeps the checked names in the listed order
function toggleModule(name) {
    const wasChecked = isChecked(name);
    const next = [];
    for (const entry of modules.value) {
        if (entry.name === name) {
            if (!wasChecked) {
                next.push(entry.name);
            }
        } else if (isChecked(entry.name)) {
            next.push(entry.name);
        }
    }
    checked.value = next;
}

//Every module checked sends an empty list: the backend then runs them all
async function sendSongs() {
    const ids = [...props.songIds];
    let names = [...checked.value];
    if (names.length === modules.value.length) {
        names = [];
    }
    isSending.value = true;
    sendError.value = null;
    try {
        await scrapeSongs(ids, names);
    } catch (error) {
        sendError.value = error;
        return;
    } finally {
        isSending.value = false;
    }
    emit('sent', ids.length);
    selection.clear();
    setOpen(false);
}
</script>
