<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('playlistsongs.addTitle', { count: openedCount }, openedCount)"
        class="add-to-playlist-dialog"
        @update:model-value="setOpen"
    >
        <p v-if="loadError !== null" class="problem">
            {{ getApiErrorText(loadError) }}
        </p>
        <p v-else-if="isLoading" class="message">{{ t('playlistsongs.loading') }}</p>
        <template v-else-if="result !== null">
            <p class="result">{{ t('playlistsongs.added', { added: result.added, name: result.name }, result.added) }}</p>
            <p v-if="result.skipped > 0" class="result">
                {{ t('playlistsongs.skipped', { n: result.skipped }, result.skipped) }}
            </p>
        </template>
        <template v-else-if="ownPlaylists.length === 0">
            <p class="message">{{ t('playlistsongs.noPlaylists') }}</p>
            <RouterLink :to="{ name: 'playlist-new' }" class="btn btn-primary" @click="setOpen(false)">
                <i class="fa-solid fa-plus"></i> {{ t('playlistsongs.newPlaylist') }}
            </RouterLink>
        </template>
        <div v-else class="playlist-list">
            <button
                v-for="playlist in ownPlaylists"
                :key="playlist.id"
                type="button"
                class="btn btn-secondary playlist-pick"
                :class="{ 'is-picked': playlist.id === pickedId }"
                :aria-pressed="playlist.id === pickedId ? 'true' : 'false'"
                :disabled="isSending"
                @click="pick(playlist)"
            >
                <span class="name">{{ playlist.name }}</span>
                <span class="playlist-count">
                    {{ t('playlistsongs.songCount', { count: playlist.song_count }, playlist.song_count) }}
                    <template v-if="playlist.expires_at !== null">· {{ t('playlistsongs.temporary') }}</template>
                </span>
            </button>
        </div>
        <p v-if="sendError !== null" class="problem">
            {{ getApiErrorText(sendError) }}
        </p>

        <template #actions>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ t(result === null ? 'playlistsongs.cancel' : 'playlistsongs.close') }}
            </button>
            <button
                v-if="result === null"
                type="button"
                class="btn btn-primary"
                :class="{ loading: isSending }"
                :disabled="isSending || pickedId === null"
                @click="send"
            >
                <i class="fa-solid fa-list-ul"></i> {{ t('playlistsongs.add') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';
import { listEntities } from '../api/library.js';
import { addPlaylistSongs } from '../api/playlists.js';
import { useAuthStore } from '../stores/auth.js';
import { usePlaylistsStore } from '../stores/playlists.js';
import { useSongSelectionStore } from '../stores/songSelection.js';
import { getApiErrorText } from '../errorTexts.js';

//All of them in one request: a user has a handful
const PLAYLISTS_LIMIT = 500;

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
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const auth = useAuthStore();
const playlists = usePlaylistsStore();
const selection = useSongSelectionStore();
const isLoading = ref(false);
const loadError = ref(null);
//The playlists the user owns, in the order the API gives them
const ownPlaylists = ref([]);
const pickedId = ref(null);
const pickedName = ref('');
const isSending = ref(false);
const sendError = ref(null);
//What the last add did: {added, skipped, name}; null until it goes
const result = ref(null);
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

//Clears the form and loads the playlists
async function start() {
    pickedId.value = null;
    pickedName.value = '';
    sendError.value = null;
    result.value = null;
    await load();
}

async function load() {
    isLoading.value = true;
    loadError.value = null;
    try {
        const answer = await listEntities('playlists', { offset: 0, limit: PLAYLISTS_LIMIT });
        ownPlaylists.value = ownOf(answer.data);
    } catch (error) {
        loadError.value = error;
    } finally {
        isLoading.value = false;
    }
}

//Only the playlists the user made: the others are read only
function ownOf(rows) {
    const own = [];
    for (const playlist of rows) {
        if (playlist.user_id === auth.user.id) {
            own.push(playlist);
        }
    }
    return own;
}

function pick(playlist) {
    pickedId.value = playlist.id;
    pickedName.value = playlist.name;
}

//The songs go to the picked playlist; the selection clears and the playlist in the store gets its new count
async function send() {
    const playlistId = pickedId.value;
    const playlistName = pickedName.value;
    isSending.value = true;
    sendError.value = null;
    try {
        const answer = await addPlaylistSongs(playlistId, props.songIds);
        selection.clear();
        await playlists.loadPlaylist(playlistId);
        result.value = {
            added: answer.added,
            skipped: answer.skipped,
            name: playlistName
        };
    } catch (error) {
        sendError.value = error;
    } finally {
        isSending.value = false;
    }
}
</script>
