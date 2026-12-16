<template>
    <section class="page playlist-view container-xxl">
        <p v-if="error !== null" class="message error">
            {{ getApiErrorText(error) }}
        </p>
        <p v-else-if="isReady && playlist === undefined" class="message">{{ t('crud.playlist.notFound') }}</p>
        <template v-else-if="playlist !== undefined">
            <div class="header">
                <h1 class="title">{{ playlist.name }}</h1>
                <span class="total">
                    {{ t('app.library.total', { total: playlist.song_ids.length }, playlist.song_ids.length) }}
                </span>
                <span v-if="isSyncing" class="total">
                    <i class="fa-solid fa-rotate fa-spin"></i> {{ t('app.playlists.syncing') }}
                </span>
                <div v-if="canEdit" class="actions">
                    <button
                        v-if="playlist.sources.length > 0"
                        type="button"
                        class="btn btn-secondary"
                        :disabled="isSyncing"
                        @click="sync"
                    >
                        <i class="fa-solid fa-rotate"></i> {{ t('app.playlists.sync') }}
                    </button>
                    <RouterLink :to="{ name: 'playlist-edit', params: { id: id } }" class="btn btn-primary">
                        <i class="fa-solid fa-pen"></i> {{ t('app.playlists.edit') }}
                    </RouterLink>
                    <button type="button" class="btn btn-danger" @click="openDelete">
                        <i class="fa-solid fa-trash"></i> {{ t('app.playlists.delete') }}
                    </button>
                </div>
            </div>

            <p v-if="syncMessage !== null" class="message">{{ syncMessage }}</p>
            <ul v-if="syncErrors.length > 0" class="sync-errors">
                <li v-for="syncError in syncErrors" :key="syncError.source">
                    {{ t('app.playlists.syncFailed', syncError) }}
                </li>
            </ul>
            <p v-if="songIds.length === 0 && !isSyncing" class="message">
                {{ t('app.library.empty') }}
            </p>
            <div class="card-grid">
                <template v-for="(songId, index) in songIds" :key="index + '-' + songId">
                    <SongCard v-if="songs.byId[songId] !== undefined" :song="songs.byId[songId]" :list-ids="songIds" />
                </template>
            </div>
        </template>

        <AppDialog v-model="isDeleteOpen" :title="t('app.playlists.deleteTitle', { name: deleteName })">
            <p v-if="deleteError !== null" class="delete-error">
                {{ getApiErrorText(deleteError) }}
            </p>
            <template #actions>
                <button type="button" class="btn btn-secondary" @click="isDeleteOpen = false">
                    {{ t('app.playlists.cancel') }}
                </button>
                <button
                    type="button"
                    class="btn btn-danger"
                    :class="{ loading: isDeleting }"
                    :disabled="isDeleting"
                    @click="confirmDelete"
                >
                    {{ t('app.playlists.delete') }}
                </button>
            </template>
        </AppDialog>
    </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import AppDialog from '../components/AppDialog.vue';
import SongCard from '../components/SongCard.vue';
import { syncPlaylist } from '../api/playlists.js';
import { useAuthStore } from '../stores/auth.js';
import { usePlaylistsStore, useSongsStore } from '../stores/library.js';
import { getApiErrorText } from '../errorTexts.js';

//After a sync is queued the playlist is read again this often, up to this many times
const POLL_MS = 3000;
const POLL_TIMES = 20;

const props = defineProps({
    id: { type: Number, required: true }
});

const { t } = useI18n();
const router = useRouter();
const auth = useAuthStore();
const playlists = usePlaylistsStore();
const songs = useSongsStore();
const error = ref(null);
const isReady = ref(false);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const deleteName = ref('');
const deleteError = ref(null);
const syncMessage = ref(null);
//Waiting for a sync that was queued: the attempts of its sources when it was asked, to see them change
const waitingFrom = ref(null);
let timer = null;

const playlist = computed(function () {
    return playlists.byId[props.id];
});

//Its entries in order; the songs come from the songs store
const songIds = computed(function () {
    return playlist.value === undefined ? [] : playlist.value.song_ids;
});

const canEdit = computed(function () {
    return auth.can('playlists.manage') && playlist.value.user_id === auth.user.id;
});

//{source, error} of each source whose last sync failed
const syncErrors = computed(function () {
    const list = [];
    for (const source of playlist.value.sources) {
        if (source.last_error) {
            list.push({ source: JSON.stringify(source.ref), error: source.last_error });
        }
    }
    return list;
});

const isSyncing = computed(function () {
    return waitingFrom.value !== null;
});

watch(function () {
    return props.id;
}, load, { immediate: true });

onBeforeUnmount(stopWaiting);

async function load() {
    error.value = null;
    isReady.value = false;
    stopWaiting();
    try {
        await Promise.all([playlists.fetch([props.id]), songs.ensureLoaded()]);
    } catch (loadError) {
        error.value = loadError;
        return;
    } finally {
        isReady.value = true;
    }
}

//The attempts of the sources as one text: it changes when any source was tried again
function attemptsOf() {
    const attempts = [];
    for (const source of playlist.value.sources) {
        attempts.push(source.attempted_at);
    }
    return JSON.stringify(attempts);
}

async function sync() {
    syncMessage.value = null;
    try {
        const answer = await syncPlaylist(props.id);
        syncMessage.value = t('crud.playlist.queued', { count: answer.queued }, answer.queued);
        if (answer.queued > 0) {
            startWaiting();
        }
    } catch (requestError) {
        error.value = requestError;
    }
}

//Reads the playlist and the songs again until a source was tried again, or for a while
function startWaiting() {
    stopWaiting();
    waitingFrom.value = attemptsOf();
    let times = 0;
    timer = setInterval(async function () {
        times += 1;
        try {
            await Promise.all([playlists.fetch([props.id]), songs.load(false, true)]);
        } catch (pollError) {
            error.value = pollError;
            stopWaiting();
            return;
        }
        if (attemptsOf() !== waitingFrom.value || times >= POLL_TIMES) {
            stopWaiting();
        }
    }, POLL_MS);
}

function stopWaiting() {
    clearInterval(timer);
    timer = null;
    waitingFrom.value = null;
}

function openDelete() {
    deleteName.value = playlist.value.name;
    deleteError.value = null;
    isDeleteOpen.value = true;
}

//Leaves the page once it is gone
async function confirmDelete() {
    isDeleting.value = true;
    deleteError.value = null;
    try {
        await playlists.remove([props.id]);
    } catch (requestError) {
        deleteError.value = requestError;
        return;
    } finally {
        isDeleting.value = false;
    }
    isDeleteOpen.value = false;
    router.push({ name: 'playlists' });
}
</script>
