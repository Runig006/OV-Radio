<template>
    <section class="page playlist-view container-xxl">
        <AppLoading v-if="!isReady && playlist === undefined && !hasLoadFailed" />
        <p v-if="isReady && playlist === undefined && !hasLoadFailed" class="message">{{ t('crud.playlist.notFound') }}</p>
        <template v-else-if="playlist !== undefined">
            <div class="header">
                <img
                    v-if="playlist.image !== null && !hasCoverFailed"
                    class="cover"
                    :src="playlist.image"
                    alt=""
                    @error="hasCoverFailed = true"
                >
                <h1 class="title">{{ playlist.name }}</h1>
                <span class="total">
                    {{ t('app.library.total', { total: listing.total ?? 0 }, listing.total ?? 0) }}
                </span>
                <span v-if="isSyncing" class="total">
                    <span class="ov-ring" aria-hidden="true"></span> {{ t('app.playlists.syncing') }}
                </span>
                <div class="actions">
                    <!-- Whoever sees the playlist makes a radio of its own from it -->
                    <button type="button" class="btn btn-secondary" @click="isMakeRadioOpen = true">
                        <i class="fa-solid fa-tower-broadcast" aria-hidden="true"></i>
                        {{ t('app.playlists.makeRadio') }}
                    </button>
                    <button
                        v-if="canEdit && playlist.sources.length > 0 && auth.can('library.add')"
                        type="button"
                        class="btn btn-secondary"
                        :disabled="isSyncing"
                        @click="sync"
                    >
                        <i class="fa-solid fa-rotate"></i> {{ t('app.playlists.sync') }}
                    </button>
                    <template v-if="canEdit">
                        <RouterLink :to="{ name: 'playlist-edit', params: { id: id } }" class="btn btn-primary">
                            <i class="fa-solid fa-pen"></i> {{ t('app.playlists.edit') }}
                        </RouterLink>
                        <button type="button" class="btn btn-danger" @click="openDelete">
                            <i class="fa-solid fa-trash"></i> {{ t('app.playlists.delete') }}
                        </button>
                    </template>
                </div>
            </div>

            <ul v-if="syncErrors.length > 0" class="sync-errors">
                <li v-for="syncError in syncErrors" :key="syncError.source">
                    {{ t('app.playlists.syncFailed', syncError) }}
                </li>
            </ul>
            <p v-if="listing.total === 0 && !isSyncing" class="message">
                {{ t('app.library.empty') }}
            </p>
            <div class="card-grid">
                <template v-for="(songId, index) in listing.ids" :key="index + '-' + songId">
                    <SongCard v-if="songs.byId[songId] !== undefined" :song="songs.byId[songId]" :listing="listing" />
                </template>
            </div>
            <InfiniteScroll
                :disabled="!listings.hasMore(listingKey) || listing.error !== null"
                :loading="listing.isLoading"
                @load-more="listings.loadMore(listingKey)"
            />
        </template>

        <RadioNameDialog
            v-model="isMakeRadioOpen"
            :title="t('app.playlists.makeRadioTitle', { name: playlist === undefined ? '' : playlist.name })"
            :confirm-text="t('radios.create')"
            :name="playlist === undefined ? '' : playlist.name"
            :is-sending="isMakingRadio"
            @confirm="makeRadio"
        />

        <AppDialog v-model="isDeleteOpen" :title="t('app.playlists.deleteTitle', { name: deleteName })">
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
import AppLoading from '../components/AppLoading.vue';
import InfiniteScroll from '../components/InfiniteScroll.vue';
import RadioNameDialog from '../components/RadioNameDialog.vue';
import SongCard from '../components/SongCard.vue';
import { syncPlaylist } from '../api/playlists.js';
import { makeRadioFromPlaylist } from '../api/radios.js';
import { useAuthStore } from '../stores/auth.js';
import { usePlaylistsStore, useRadiosStore, useSongsStore } from '../stores/library.js';
import { useListingsStore } from '../stores/listings.js';
import { useToastStore } from '../stores/toasts.js';

const props = defineProps({
    id: { type: Number, required: true }
});

//The backend answers 404 for a playlist it does not have
const NOT_FOUND_STATUS = 404;

const { t } = useI18n();
const router = useRouter();
const auth = useAuthStore();
const playlists = usePlaylistsStore();
const radios = useRadiosStore();
const songs = useSongsStore();
const listings = useListingsStore();
const toasts = useToastStore();
//Asking for the playlist failed: the not found text does not show, the toast said what failed
const hasLoadFailed = ref(false);
const isReady = ref(false);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const deleteName = ref('');
//The dialog that names the radio made from the playlist, and its request
const isMakeRadioOpen = ref(false);
const isMakingRadio = ref(false);
//The cover did not load: the header goes on without it
const hasCoverFailed = ref(false);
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
    return playlist.value.can_edit;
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

//A new cover is tried again from scratch
watch(function () {
    return playlist.value === undefined ? null : playlist.value.image;
}, function () {
    hasCoverFailed.value = false;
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

//A new radio with the songs the playlist has now; its page opens
async function makeRadio(name) {
    isMakingRadio.value = true;
    let made = null;
    try {
        made = radios.put(await makeRadioFromPlaylist(props.id, name));
    } catch (requestError) {
        toasts.showError(requestError);
        return;
    } finally {
        isMakingRadio.value = false;
    }
    isMakeRadioOpen.value = false;
    toasts.showSuccess(t('app.playlists.radioMade', { name: made.name }));
    const target = {
        name: 'radio',
        params: {
            id: made.id
        }
    };
    router.push(target);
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
