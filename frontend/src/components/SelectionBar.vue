<template>
    <div
        v-if="isShown"
        class="selection-bar"
        :class="{ 'has-problem': actionError !== null }"
        role="region"
        :aria-label="t('app.selection.label')"
    >
        <p class="count" aria-live="polite">
            <template v-if="selection.isActive">
                <span>{{ t('app.selection.count', { count: selection.count }, selection.count) }}</span>
                <span v-if="selection.isCapped">{{ t('app.selection.max', { max: selection.MAX_SELECTED }) }}</span>
            </template>
            <span v-else>{{ t('app.selection.sent', { count: sentCount }, sentCount) }}</span>
        </p>
        <div v-if="selection.isActive" class="actions">
            <button
                v-if="canManage"
                type="button"
                class="btn btn-secondary labelled"
                :disabled="isBusy"
                :title="t('app.selection.edit')"
                :aria-label="t('app.selection.edit')"
                @click="isEditorOpen = true"
            >
                <i class="fa-solid fa-pen" aria-hidden="true"></i>
                <span class="label">{{ t('app.selection.edit') }}</span>
            </button>
            <button
                v-if="canManage"
                type="button"
                class="btn btn-secondary labelled"
                :disabled="isBusy"
                :title="t('app.selection.scrape')"
                :aria-label="t('app.selection.scrape')"
                @click="isScrapeOpen = true"
            >
                <i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i>
                <span class="label">{{ t('app.selection.scrape') }}</span>
            </button>
            <button
                v-if="canManage"
                type="button"
                class="btn btn-secondary labelled"
                :disabled="isBusy"
                :title="t('app.selection.redownload')"
                :aria-label="t('app.selection.redownload')"
                @click="isRedownloadOpen = true"
            >
                <i class="fa-solid fa-cloud-arrow-down" aria-hidden="true"></i>
                <span class="label">{{ t('app.selection.redownload') }}</span>
            </button>
            <button
                v-if="canManage && markIds.length > 0"
                type="button"
                class="btn btn-secondary labelled"
                :disabled="isBusy"
                :title="t('app.selection.markTagged')"
                :aria-label="t('app.selection.markTagged')"
                @click="markTagged"
            >
                <i class="fa-solid fa-check" aria-hidden="true"></i>
                <span class="label">{{ t('app.selection.markTagged') }}</span>
            </button>
            <button
                type="button"
                class="btn btn-secondary btn-icon"
                :disabled="isBusy"
                :title="t('app.selection.selectAll')"
                :aria-label="t('app.selection.selectAll')"
                @click="selectAll"
            >
                <i class="fa-solid fa-list-check" aria-hidden="true"></i>
            </button>
            <button
                v-if="canAddToPlaylist"
                type="button"
                class="btn btn-secondary btn-icon"
                :disabled="isBusy"
                :title="t('playlistsongs.addButton')"
                :aria-label="t('playlistsongs.addButton')"
                @click="isPlaylistOpen = true"
            >
                <i class="fa-solid fa-list-ul" aria-hidden="true"></i>
            </button>
            <button
                v-if="canManage && keepIds.length > 0"
                type="button"
                class="btn btn-secondary btn-icon"
                :disabled="isBusy"
                :title="t('app.selection.keep')"
                :aria-label="t('app.selection.keep')"
                @click="keep"
            >
                <i class="fa-solid fa-thumbtack" aria-hidden="true"></i>
            </button>
            <button
                v-if="canRemoveFromPlaylist"
                type="button"
                class="btn btn-danger btn-icon"
                :disabled="isBusy"
                :title="t('playlistsongs.removeButton')"
                :aria-label="t('playlistsongs.removeButton')"
                @click="openRemove"
            >
                <i class="fa-solid fa-minus" aria-hidden="true"></i>
            </button>
            <button
                v-if="canManage && deleteIds.length > 0"
                type="button"
                class="btn btn-danger btn-icon"
                :disabled="isBusy"
                :title="t('app.selection.delete')"
                :aria-label="t('app.selection.delete')"
                @click="openDelete"
            >
                <i class="fa-solid fa-trash" aria-hidden="true"></i>
            </button>
            <button
                type="button"
                class="btn btn-secondary btn-icon"
                :title="t('app.selection.clear')"
                :aria-label="t('app.selection.clear')"
                @click="selection.clear()"
            >
                <i class="fa-solid fa-xmark" aria-hidden="true"></i>
            </button>
        </div>
        <p v-if="actionError !== null" class="problem">
            {{ getApiErrorText(actionError) }}
        </p>
    </div>

    <!-- Outside the bar: an open dialog stays up when the selection empties -->
    <SongBatchEditor v-model="isEditorOpen" :song-ids="selection.ids" />
    <AddToPlaylistDialog v-model="isPlaylistOpen" :song-ids="selection.ids" />
    <ScrapeDialog v-model="isScrapeOpen" :song-ids="selection.ids" @sent="showSent" />
    <RedownloadDialog v-model="isRedownloadOpen" :song-ids="selection.ids" />
    <AppDialog
        v-model="isRemoveOpen"
        :title="t('playlistsongs.removeTitle', { count: selection.count, name: currentPlaylistName }, selection.count)"
    >
        <p>{{ t('playlistsongs.removeText') }}</p>
        <p v-if="removeError !== null" class="problem">
            {{ getApiErrorText(removeError) }}
        </p>
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="isRemoveOpen = false">
                {{ t('playlistsongs.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-danger"
                :class="{ loading: isRemoving }"
                :disabled="isRemoving"
                @click="confirmRemove"
            >
                <i class="fa-solid fa-minus" aria-hidden="true"></i> {{ t('playlistsongs.confirmRemove') }}
            </button>
        </template>
    </AppDialog>
    <AppDialog
        v-model="isDeleteOpen"
        :title="t('app.selection.deleteTitle', { count: deleteIds.length }, deleteIds.length)"
    >
        <p>{{ t('app.selection.deleteText') }}</p>
        <p v-if="deleteError !== null" class="problem">
            {{ getApiErrorText(deleteError) }}
        </p>
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="isDeleteOpen = false">
                {{ t('app.selection.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-danger"
                :class="{ loading: isDeleting }"
                :disabled="isDeleting"
                @click="confirmDelete"
            >
                <i class="fa-solid fa-trash" aria-hidden="true"></i> {{ t('app.selection.confirmDelete') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute } from 'vue-router';
import AppDialog from './AppDialog.vue';
import SongBatchEditor from './SongBatchEditor.vue';
import AddToPlaylistDialog from './AddToPlaylistDialog.vue';
import ScrapeDialog from './ScrapeDialog.vue';
import RedownloadDialog from './RedownloadDialog.vue';
import { INFO_STATUS } from '../infoStatus.js';
import { SONG_STATUS } from '../songStatus.js';
import { useAuthStore } from '../stores/auth.js';
import { useListingsStore } from '../stores/listings.js';
import { usePlaylistsStore, useSongsStore } from '../stores/library.js';
import { useSongSelectionStore } from '../stores/songSelection.js';
import { useSongWindowStore } from '../stores/songWindow.js';
import { getApiErrorText } from '../errorTexts.js';

//How long the bar says which songs a scrape sent
const SENT_MESSAGE_MS = 4000;

//The statuses a song can be deleted in
const DELETE_STATUSES = [
    SONG_STATUS.READY,
    SONG_STATUS.ALTERED,
    SONG_STATUS.FAILED,
    SONG_STATUS.TAG_FAILED,
    SONG_STATUS.TAG_UNSURE,
    SONG_STATUS.MISSING
];

const { t } = useI18n();
const route = useRoute();
const auth = useAuthStore();
const selection = useSongSelectionStore();
const songWindow = useSongWindowStore();
const songs = useSongsStore();
const playlists = usePlaylistsStore();
const listings = useListingsStore();
const isPlaylistOpen = ref(false);
const isScrapeOpen = ref(false);
const isRedownloadOpen = ref(false);
const isRemoveOpen = ref(false);
const isRemoving = ref(false);
const removeError = ref(null);
const isBusy = ref(false);
const actionError = ref(null);
const isEditorOpen = ref(false);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const deleteError = ref(null);
//How many songs the last scrape sent; the bar says so for a while, then goes
const sentCount = ref(null);
let sentTimer = null;

//The bar is on screen while songs are picked, and for a while after a scrape sent them
const isShown = computed(function () {
    return selection.isActive || sentCount.value !== null;
});

const canManage = computed(function () {
    return auth.can('library.manage');
});

//Adding to a playlist is for whoever may manage them
const canAddToPlaylist = computed(function () {
    return auth.can('playlists.manage');
});

//The playlist of the page, when the page is one playlist
const currentPlaylist = computed(function () {
    if (route.name !== 'playlist') {
        return undefined;
    }
    return playlists.byId[Number(route.params.id)];
});

const currentPlaylistName = computed(function () {
    return currentPlaylist.value?.name ?? '';
});

//Only on a playlist of the user himself: the songs come out of it
const canRemoveFromPlaylist = computed(function () {
    const playlist = currentPlaylist.value;
    if (!auth.can('playlists.manage') || playlist === undefined) {
        return false;
    }
    return playlist.user_id === auth.user.id;
});

//The rows of the picked songs the store has, in the order they were picked
const rows = computed(function () {
    const found = [];
    for (const id of selection.ids) {
        if (songs.byId[id] !== undefined) {
            found.push(songs.byId[id]);
        }
    }
    return found;
});

const keepIds = computed(function () {
    return idsWhere(isTemporary);
});

const deleteIds = computed(function () {
    return idsWhere(isDeletable);
});

const markIds = computed(function () {
    return idsWhere(isNotTagged);
});

//The picked songs of a kind that the batch action takes
function idsWhere(test) {
    const ids = [];
    for (const row of rows.value) {
        if (test(row)) {
            ids.push(row.id);
        }
    }
    return ids;
}

function isTemporary(row) {
    return row.expires_at !== null;
}

function isDeletable(row) {
    return DELETE_STATUSES.includes(row.status);
}

function isNotTagged(row) {
    return row.info_status !== INFO_STATUS.TAGGED;
}

//One request at a time: the buttons wait for it, and what it fails with shows in the bar
async function runRequest(request) {
    isBusy.value = true;
    actionError.value = null;
    try {
        await request();
    } catch (error) {
        actionError.value = error;
    } finally {
        isBusy.value = false;
    }
}

//The list has only the songs seen so far: the rest up to the limit are asked first
async function selectAll() {
    const key = listings.findOpenSongsKey();
    await runRequest(async function () {
        await listings.loadUpTo(key, selection.MAX_SELECTED);
        selection.selectAll(listings.of(key));
    });
}

//A temporary song kept for good has no expiry any more
async function keep() {
    const items = [];
    for (const id of keepIds.value) {
        items.push({ id: id, expires_at: null });
    }
    await runRequest(async function () {
        await songs.save(items);
    });
}

//A person marks the picked songs as ready; the ones already tagged are left out by the button
async function markTagged() {
    const items = [];
    for (const id of markIds.value) {
        items.push({ id: id, info_status: INFO_STATUS.TAGGED });
    }
    await runRequest(async function () {
        await songs.save(items);
    });
}

//The scraped songs leave the selection; the sent message stays for SENT_MESSAGE_MS, then the bar goes
function showSent(count) {
    selection.clear();
    clearTimeout(sentTimer);
    sentCount.value = count;
    sentTimer = setTimeout(hideSent, SENT_MESSAGE_MS);
}

function hideSent() {
    clearTimeout(sentTimer);
    sentTimer = null;
    sentCount.value = null;
}

//Asks first; the songs go when the dialog is confirmed
function openDelete() {
    deleteError.value = null;
    isDeleteOpen.value = true;
}

//The songs go and the selection clears
async function confirmDelete() {
    const ids = deleteIds.value;
    isDeleting.value = true;
    deleteError.value = null;
    try {
        await songs.remove(ids);
    } catch (error) {
        deleteError.value = error;
        return;
    } finally {
        isDeleting.value = false;
    }
    isDeleteOpen.value = false;
    selection.clear();
}

//Asks first; the songs leave the playlist when the dialog is confirmed
function openRemove() {
    removeError.value = null;
    isRemoveOpen.value = true;
}

//The songs leave the playlist of the page and stay in the library: the playlist is saved with the songs it keeps
async function confirmRemove() {
    const ids = [...selection.ids];
    isRemoving.value = true;
    removeError.value = null;
    try {
        const found = await playlists.fetch([currentPlaylist.value.id]);
        const playlist = found[0];
        const kept = [];
        for (const entry of playlist.entries) {
            if (!ids.includes(entry.song_id)) {
                kept.push({ song_id: entry.song_id, source_id: entry.source_id });
            }
        }
        await playlists.save([{ id: playlist.id, songs: kept }]);
        selection.clear();
    } catch (error) {
        removeError.value = error;
        return;
    } finally {
        isRemoving.value = false;
    }
    isRemoveOpen.value = false;
}

//Escape leaves the selection, unless a dialog is open: that one takes the key
function onKeydown(event) {
    if (event.key !== 'Escape' || !selection.isActive) {
        return;
    }
    if (document.querySelector('dialog[open]') !== null) {
        return;
    }
    //The song window is open: Escape closes it, the selection stays
    if (songWindow.songId !== null) {
        return;
    }
    selection.clear();
}

//Another page: the selection was about the old list
watch(function () {
    return route.fullPath;
}, function () {
    selection.clear();
    hideSent();
});

//Picking again takes the sent message away at once
watch(function () {
    return selection.isActive;
}, function (active) {
    if (active) {
        hideSent();
    }
});

//A song that leaves the store (deleted elsewhere) leaves the selection too
watch(function () {
    const gone = [];
    for (const id of selection.ids) {
        if (songs.byId[id] === undefined) {
            gone.push(id);
        }
    }
    return gone;
}, function (gone) {
    if (gone.length > 0) {
        selection.remove(gone);
    }
});

onMounted(function () {
    //Capture phase: it runs before the bubble listener of SongWindow, so it still sees the window open
    document.addEventListener('keydown', onKeydown, true);
});

onBeforeUnmount(function () {
    document.removeEventListener('keydown', onKeydown, true);
    clearTimeout(sentTimer);
});
</script>
