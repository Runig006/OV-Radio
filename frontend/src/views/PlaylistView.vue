<template>
    <section class="page playlist-view container-xxl">
        <AppLoading v-if="!isReady && playlist === undefined && !hasLoadFailed" />
        <StateMessage v-if="hasLoadFailed && playlist === undefined" can-retry @retry="load" />
        <StateMessage v-else-if="isReady && playlist === undefined" :text="t('crud.playlist.notFound')" />
        <template v-else-if="playlist !== undefined">
            <PageHeader
                :title="playlist.name"
                :total="t('app.library.total', { total: listing.total ?? 0 }, listing.total ?? 0)"
            >
                <template #before>
                    <img
                        v-if="playlist.image !== null && !hasCoverFailed"
                        class="cover"
                        :src="playlist.image"
                        alt=""
                        @error="hasCoverFailed = true"
                    >
                </template>
                <template #note>
                    <span v-if="isSyncing" class="total">
                        <span class="ov-ring" aria-hidden="true"></span> {{ t('app.playlists.syncing') }}
                    </span>
                </template>
                <template #actions>
                    <!-- Whoever sees the playlist adds its songs to a radio it edits -->
                    <IconButton
                        class="action-tile small"
                        icon="tower-broadcast"
                        :label="t('radios.addButton')"
                        @click="isRadioOpen = true"
                    />
                    <IconButton
                        class="action-tile small"
                        icon="download"
                        :label="t('playlistsongs.downloadButton')"
                        :is-busy="isDownloading"
                        @click="download"
                    />
                    <IconButton
                        v-if="canEdit && playlist.sources.length > 0 && auth.can('library.add')"
                        class="action-tile small"
                        icon="rotate"
                        :label="t('app.playlists.sync')"
                        :disabled="isSyncing"
                        @click="sync"
                    />
                    <template v-if="canEdit">
                        <IconButton
                            class="action-tile small"
                            icon="pen"
                            variant="primary"
                            :label="t('app.playlists.edit')"
                            :to="{ name: 'playlist-edit', params: { id: id } }"
                        />
                        <IconButton
                            class="action-tile small"
                            icon="trash"
                            variant="danger"
                            :label="t('app.playlists.delete')"
                            @click="openDelete"
                        />
                    </template>
                </template>
            </PageHeader>

            <ul v-if="syncErrors.length > 0" class="sync-errors">
                <li v-for="syncError in syncErrors" :key="syncError.source">
                    {{ t('app.playlists.syncFailed', syncError) }}
                </li>
            </ul>
            <StateMessage v-if="listing.total === 0 && !isSyncing" :text="t('app.library.empty')" />
            <div class="card-grid">
                <template v-for="(songId, index) in listing.ids" :key="index + '-' + songId">
                    <SongCard v-if="songs.byId[songId] !== undefined" :song="songs.byId[songId]" :listing="listing" />
                </template>
            </div>
            <ListingScroll :listing-key="listingKey" />
        </template>

        <AddToRadioDialog v-model="isRadioOpen" :filter="songsFilter" :count="listing.total ?? 0" />

        <ConfirmDialog
            v-model="isDeleteOpen"
            :title="t('app.playlists.deleteTitle', { name: deleteName })"
            :confirm-text="t('app.playlists.delete')"
            icon="trash"
            :is-busy="isDeleting"
            @confirm="confirmDelete"
        />
    </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import AddToRadioDialog from '../components/AddToRadioDialog.vue';
import AppLoading from '../components/AppLoading.vue';
import ConfirmDialog from '../components/ConfirmDialog.vue';
import IconButton from '../components/IconButton.vue';
import ListingScroll from '../components/ListingScroll.vue';
import PageHeader from '../components/PageHeader.vue';
import SongCard from '../components/SongCard.vue';
import StateMessage from '../components/StateMessage.vue';
import { useBusyRequest } from '../composables/useBusyRequest.js';
import { useListing } from '../composables/useListing.js';
import { syncPlaylist } from '../api/playlists.js';
import { prepareSongsDownload, songsDownloadUrl } from '../api/songs.js';
import { useAuthStore } from '../stores/auth.js';
import { usePlaylistsStore, useSongsStore } from '../stores/library.js';
import { useToastStore } from '../stores/toasts.js';
import { refText } from '../utils.js';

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
const toasts = useToastStore();
//Asking for the playlist failed: the not found text does not show, the toast said what failed
const hasLoadFailed = ref(false);
const isReady = ref(false);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const deleteName = ref('');
//The dialog that adds the songs of the playlist to a radio
const isRadioOpen = ref(false);
const { isBusy: isDownloading, run: runDownload } = useBusyRequest();
//The cover did not load: the header goes on without it
const hasCoverFailed = ref(false);
//Waiting for a sync that was queued: the attempts of its sources when it was asked, to see them change
const waitingFrom = ref(null);

const playlist = computed(function () {
    return playlists.byId[props.id];
});

//The songs of the playlist, in its order
const listingKey = computed(function () {
    return 'playlist:' + props.id;
});

const { listing } = useListing(listingKey, 'playlist-songs', function () {
    return { id: props.id };
});

//The songs of the playlist as the list filter of the songs, in the order of the playlist
const songsFilter = computed(function () {
    return {
        filters: {
            playlist_ids: [props.id]
        },
        sort: 'playlist'
    };
});

const canEdit = computed(function () {
    return playlist.value.can_edit;
});

//{source, error} of each source whose last sync failed
const syncErrors = computed(function () {
    const list = [];
    for (const source of playlist.value.sources) {
        if (source.last_error) {
            list.push({ source: refText(source.ref), error: source.last_error });
        }
    }
    return list;
});

const isSyncing = computed(function () {
    return waitingFrom.value !== null;
});

//A new cover is tried again from scratch
watch(function () {
    return playlist.value === undefined ? null : playlist.value.image;
}, function () {
    hasCoverFailed.value = false;
});

//Another playlist is asked for again
watch(function () {
    return props.id;
}, load, { immediate: true });

//The WS brings the playlist again: the sync ended once a source was tried again
watch(playlist, function () {
    if (waitingFrom.value !== null && playlist.value !== undefined && attemptsOf() !== waitingFrom.value) {
        waitingFrom.value = null;
    }
});

//The playlist is asked for; a 404 shows the not found text
async function load() {
    hasLoadFailed.value = false;
    isReady.value = false;
    waitingFrom.value = null;
    try {
        await playlists.fetch([props.id]);
    } catch (loadError) {
        if (loadError.statusCode !== NOT_FOUND_STATUS) {
            hasLoadFailed.value = true;
            toasts.showError(loadError);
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

//The songs of the playlist are prepared on the backend and the browser goes to the ticket, which saves the file or the zip
function download() {
    const filter = songsFilter.value;
    runDownload(async function () {
        const answer = await prepareSongsDownload(filter);
        window.location.assign(songsDownloadUrl(answer.ticket));
    });
}

async function sync() {
    //Taken before asking: a quick sync can end before its answer comes
    const attempts = attemptsOf();
    try {
        const answer = await syncPlaylist(props.id);
        toasts.showSuccess(t('crud.playlist.queued', { count: answer.queued }, answer.queued));
        if (answer.queued > 0 && attemptsOf() === attempts) {
            waitingFrom.value = attempts;
        }
    } catch (requestError) {
        toasts.showError(requestError);
    }
}

function openDelete() {
    deleteName.value = playlist.value.name;
    isDeleteOpen.value = true;
}

//Leaves the page once it is gone
async function confirmDelete() {
    isDeleting.value = true;
    try {
        await playlists.remove([props.id]);
    } catch (requestError) {
        toasts.showError(requestError);
        return;
    } finally {
        isDeleting.value = false;
    }
    isDeleteOpen.value = false;
    router.push({ name: 'playlists' });
}
</script>
