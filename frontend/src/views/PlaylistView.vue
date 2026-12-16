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
                    {{ t('app.library.total', { total: listing.total ?? 0 }, listing.total ?? 0) }}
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
            <p v-if="listing.total === 0 && !isSyncing" class="message">
                {{ t('app.library.empty') }}
            </p>
            <p v-if="listing.error !== null" class="message error">
                {{ getApiErrorText(listing.error) }}
            </p>
            <div class="card-grid">
                <template v-for="(songId, index) in listing.ids" :key="index + '-' + songId">
                    <SongCard v-if="songs.byId[songId] !== undefined" :song="songs.byId[songId]" :list-ids="listing.ids" />
                </template>
            </div>
            <InfiniteScroll
                :disabled="!listings.hasMore(listingKey) || listing.error !== null"
                :loading="listing.isLoading"
                @load-more="listings.loadMore(listingKey)"
            />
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
import InfiniteScroll from '../components/InfiniteScroll.vue';
import SongCard from '../components/SongCard.vue';
import { syncPlaylist } from '../api/playlists.js';
import { useAuthStore } from '../stores/auth.js';
import { usePlaylistsStore, useSongsStore } from '../stores/library.js';
import { useListingsStore } from '../stores/listings.js';
import { getApiErrorText } from '../errorTexts.js';

const props = defineProps({
    id: { type: Number, required: true }
});

//The backend answers 404 for a playlist it does not have
const NOT_FOUND_STATUS = 404;

const { t } = useI18n();
const router = useRouter();
const auth = useAuthStore();
const playlists = usePlaylistsStore();
const songs = useSongsStore();
const listings = useListingsStore();
const error = ref(null);
const isReady = ref(false);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const deleteName = ref('');
const deleteError = ref(null);
const syncMessage = ref(null);
//Waiting for a sync that was queued: the attempts of its sources when it was asked, to see them change
const waitingFrom = ref(null);
//The list of the songs this page holds open
let openedKey = null;

const playlist = computed(function () {
    return playlists.byId[props.id];
});

//The songs of the playlist, in its order
const listingKey = computed(function () {
    return 'playlist:' + props.id;
});

const listing = computed(function () {
    return listings.of(listingKey.value);
});

const canEdit = computed(function () {
    return auth.can('playlists.manage') && playlist.value.user_id === auth.user.id;
});

//{source, error} of each source whose last sync failed
const syncErrors = computed(function () {
    const list = [];
    for (const source of playlist.value.sources) {
        if (source.last_error) {
            list.push({ source: Object.values(source.ref).join(' '), error: source.last_error });
        }
    }
    return list;
});

const isSyncing = computed(function () {
    return waitingFrom.value !== null;
});

//The list of the playlist opens for its id, and the one of the old id closes
watch(function () {
    return props.id;
}, function () {
    if (openedKey !== null) {
        listings.close(openedKey);
    }
    openedKey = listingKey.value;
    listings.open(listingKey.value, 'playlist-songs', { id: props.id });
    load();
}, { immediate: true });

onBeforeUnmount(function () {
    listings.close(listingKey.value);
});

//The WS brings the playlist again: the sync ended once a source was tried again
watch(playlist, function () {
    if (waitingFrom.value !== null && playlist.value !== undefined && attemptsOf() !== waitingFrom.value) {
        waitingFrom.value = null;
    }
});

//The playlist is asked for; a 404 shows the not found text
async function load() {
    error.value = null;
    isReady.value = false;
    waitingFrom.value = null;
    try {
        await playlists.fetch([props.id]);
    } catch (loadError) {
        if (loadError.statusCode !== NOT_FOUND_STATUS) {
            error.value = loadError;
        }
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
    //Taken before asking: a quick sync can end before its answer comes
    const attempts = attemptsOf();
    try {
        const answer = await syncPlaylist(props.id);
        syncMessage.value = t('crud.playlist.queued', { count: answer.queued }, answer.queued);
        if (answer.queued > 0 && attemptsOf() === attempts) {
            waitingFrom.value = attempts;
        }
    } catch (requestError) {
        error.value = requestError;
    }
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
