<template>
    <div
        v-if="selection.isActive"
        class="selection-bar"
        role="region"
        :aria-label="t('app.selection.label')"
    >
        <p class="count" aria-live="polite">
            <span>{{ t('app.selection.count', { count: selection.count }, selection.count) }}</span>
            <span v-if="selection.isCapped">{{ t('app.selection.max', { max: selection.MAX_SELECTED }) }}</span>
        </p>
        <div class="actions">
            <button
                v-if="canManage && isTrashSelection"
                type="button"
                class="btn btn-secondary labelled"
                :class="{ loading: isBusy }"
                :disabled="isBusy"
                :title="t('app.selection.restore')"
                :aria-label="t('app.selection.restore')"
                @click="restore"
            >
                <i class="fa-solid fa-trash-can-arrow-up" aria-hidden="true"></i>
                <span class="label">{{ t('app.selection.restore') }}</span>
            </button>
            <button
                v-if="canManage && isLiveSelection"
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
                v-if="canManage && isLiveSelection"
                type="button"
                class="btn btn-secondary labelled"
                :disabled="isBusy"
                :title="t('app.songWindow.scrape')"
                :aria-label="t('app.songWindow.scrape')"
                @click="isScrapeOpen = true"
            >
                <i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i>
                <span class="label">{{ t('app.songWindow.scrape') }}</span>
            </button>
            <button
                v-if="canManage && isLiveSelection"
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
                v-if="canManage && isLiveSelection && markIds.length > 0"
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
            <a
                v-if="isLiveSelection && downloadIds.length > 0"
                class="btn btn-secondary btn-icon"
                :href="downloadUrl"
                download
                :title="t('app.selection.download', { count: downloadIds.length }, downloadIds.length)"
                :aria-label="t('app.selection.download', { count: downloadIds.length }, downloadIds.length)"
            >
                <i class="fa-solid fa-download" aria-hidden="true"></i>
            </a>
            <button
                v-if="canAddToPlaylist && isLiveSelection"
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
                v-if="canAddToRadio && isLiveSelection"
                type="button"
                class="btn btn-secondary btn-icon"
                :disabled="isBusy"
                :title="t('radios.addButton')"
                :aria-label="t('radios.addButton')"
                @click="isRadioOpen = true"
            >
                <i class="fa-solid fa-tower-broadcast" aria-hidden="true"></i>
            </button>
            <button
                v-if="canManage && isLiveSelection && keepIds.length > 0"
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
                v-if="canRemoveFromPlaylist && isLiveSelection"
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
                v-if="canRemoveFromRadio && isLiveSelection"
                type="button"
                class="btn btn-danger btn-icon"
                :disabled="isBusy"
                :title="t('radios.removeButton')"
                :aria-label="t('radios.removeButton')"
                @click="isRemoveRadioOpen = true"
            >
                <i class="fa-solid fa-minus" aria-hidden="true"></i>
            </button>
            <button
                v-if="canManage && isTrashSelection"
                type="button"
                class="btn btn-danger btn-icon"
                :disabled="isBusy"
                :title="t('app.selection.deleteForGood')"
                :aria-label="t('app.selection.deleteForGood')"
                @click="isDeleteForGoodOpen = true"
            >
                <i class="fa-solid fa-trash" aria-hidden="true"></i>
            </button>
            <button
                v-if="canManage && isLiveSelection && deleteIds.length > 0"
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
    </div>

    <!-- Outside the bar: an open dialog stays up when the selection empties -->
    <SongBatchEditor v-model="isEditorOpen" :song-ids="selection.ids" />
    <AddToPlaylistDialog v-model="isPlaylistOpen" :song-ids="selection.ids" @added="selection.clear()" />
    <AddToRadioDialog v-model="isRadioOpen" :song-ids="selection.ids" @added="selection.clear()" />
    <ScrapeDialog v-model="isScrapeOpen" :song-ids="selection.ids" @sent="selection.clear()" />
    <RedownloadDialog v-model="isRedownloadOpen" :song-ids="selection.ids" />
    <AppDialog
        v-model="isRemoveOpen"
        :title="t('playlistsongs.removeTitle', { count: selection.count, name: currentPlaylistName }, selection.count)"
    >
        <p>{{ t('playlistsongs.removeText') }}</p>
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
        v-model="isRemoveRadioOpen"
        :title="t('radios.removeTitle', { count: selection.count, name: currentRadioName }, selection.count)"
    >
        <p>{{ t('radios.removeText') }}</p>
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="isRemoveRadioOpen = false">
                {{ t('radios.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-danger"
                :class="{ loading: isRemovingRadio }"
                :disabled="isRemovingRadio"
                @click="confirmRemoveRadio"
            >
                <i class="fa-solid fa-minus" aria-hidden="true"></i> {{ t('radios.confirmRemove') }}
            </button>
        </template>
    </AppDialog>
    <AppDialog
        v-model="isDeleteOpen"
        :title="t('app.selection.deleteTitle', { count: deleteIds.length }, deleteIds.length)"
    >
        <p>{{ t('app.selection.deleteText') }}</p>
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
    <AppDialog
        v-model="isDeleteForGoodOpen"
        :title="t('app.selection.deleteForGoodTitle', { count: trashIds.length }, trashIds.length)"
    >
        <p>{{ t('app.selection.deleteForGoodText') }}</p>
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="isDeleteForGoodOpen = false">
                {{ t('app.selection.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-danger"
                :class="{ loading: isDeletingForGood }"
                :disabled="isDeletingForGood"
                @click="confirmDeleteForGood"
            >
                <i class="fa-solid fa-trash" aria-hidden="true"></i> {{ t('app.selection.confirmDeleteForGood') }}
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
import AddToRadioDialog from './AddToRadioDialog.vue';
import ScrapeDialog from './ScrapeDialog.vue';
import RedownloadDialog from './RedownloadDialog.vue';
import { removePlaylistSongs } from '../api/playlists.js';
import { removeRadioSongs } from '../api/radios.js';
import { deleteSongsForGood, restoreSongs, songsDownloadUrl } from '../api/songs.js';
import { CATALOG_FILE_STATUSES } from '../fileStatus.js';
import { INFO_STATUS } from '../infoStatus.js';
import { SONG_STATUS } from '../songStatus.js';
import { useAuthStore } from '../stores/auth.js';
import { useListingsStore } from '../stores/listings.js';
import { usePlaylistsStore, useRadiosStore, useSongsStore } from '../stores/library.js';
import { useSongSelectionStore } from '../stores/songSelection.js';
import { useSongWindowStore } from '../stores/songWindow.js';
import { useToastStore } from '../stores/toasts.js';

//The statuses a song can be deleted in
const DELETE_STATUSES = [
    SONG_STATUS.READY,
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
const radios = useRadiosStore();
const listings = useListingsStore();
const toasts = useToastStore();
const isPlaylistOpen = ref(false);
const isRadioOpen = ref(false);
const isRemoveRadioOpen = ref(false);
const isRemovingRadio = ref(false);
const isScrapeOpen = ref(false);
const isRedownloadOpen = ref(false);
const isRemoveOpen = ref(false);
const isRemoving = ref(false);
const isBusy = ref(false);
const isEditorOpen = ref(false);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const isDeleteForGoodOpen = ref(false);
const isDeletingForGood = ref(false);

const canManage = computed(function () {
    return auth.can('library.edit');
});

//Anyone can be an editor of a playlist shared with them: the dialog lists the ones the user edits
const canAddToPlaylist = computed(function () {
    return auth.can('library.view');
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

//Only on a playlist the user edits: the songs come out of it
const canRemoveFromPlaylist = computed(function () {
    const playlist = currentPlaylist.value;
    return playlist !== undefined && playlist.can_edit;
});

//Whoever sees the library can add songs to a radio, the ones it edits (the dialog lists only those)
const canAddToRadio = computed(function () {
    return auth.can('library.view');
});

//The radio of the page, when the page is one radio
const currentRadio = computed(function () {
    if (route.name !== 'radio') {
        return undefined;
    }
    return radios.byId[Number(route.params.id)];
});

const currentRadioName = computed(function () {
    return currentRadio.value?.name ?? '';
});

//Only on a radio the user edits: the songs come out of it
const canRemoveFromRadio = computed(function () {
    const radio = currentRadio.value;
    return radio !== undefined && radio.can_edit;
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

//The picked songs that are in the trash: they can only be restored or deleted for good
const trashIds = computed(function () {
    return idsWhere(isInTrash);
});

const isTrashSelection = computed(function () {
    return rows.value.length > 0 && trashIds.value.length === rows.value.length;
});

//No picked song is in the trash
const isLiveSelection = computed(function () {
    return trashIds.value.length === 0;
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

//Only the songs with their file in the catalog download; one is its file, more a zip
const downloadIds = computed(function () {
    return idsWhere(hasCatalogFile);
});

const downloadUrl = computed(function () {
    return songsDownloadUrl(downloadIds.value);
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

function isInTrash(row) {
    return row.deleted_at !== null && row.deleted_at !== undefined;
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

function hasCatalogFile(row) {
    return CATALOG_FILE_STATUSES.includes(row.file_status);
}

//One request at a time: the buttons wait for it, and what it fails with goes to a toast
async function runRequest(request) {
    isBusy.value = true;
    try {
        await request();
    } catch (error) {
        toasts.showError(error);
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

//Asks first; the songs go when the dialog is confirmed
function openDelete() {
    isDeleteOpen.value = true;
}

//The songs go and the selection clears
async function confirmDelete() {
    const ids = deleteIds.value;
    isDeleting.value = true;
    try {
        await songs.remove(ids);
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isDeleting.value = false;
    }
    isDeleteOpen.value = false;
    selection.clear();
}

//The songs of the trash are downloaded again when a module can; the ones it cannot stay in the trash
async function restore() {
    const ids = trashIds.value;
    await runRequest(async function () {
        const answer = await restoreSongs(ids);
        //The restored songs leave the trash list at once
        for (const id of answer.restored) {
            songs.forget(id);
        }
        selection.clear();
        toasts.showSuccess(t('app.selection.restored', { count: answer.restored.length }, answer.restored.length));
        if (answer.not_downloadable.length > 0) {
            toasts.showSuccess(t('app.selection.notRestored', { count: answer.not_downloadable.length }, answer.not_downloadable.length));
        }
    });
}

//The songs of the trash are gone for good and leave the list; the selection clears
async function confirmDeleteForGood() {
    const ids = trashIds.value;
    isDeletingForGood.value = true;
    try {
        await deleteSongsForGood(ids);
        for (const id of ids) {
            songs.forget(id);
        }
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isDeletingForGood.value = false;
    }
    isDeleteForGoodOpen.value = false;
    selection.clear();
}

//Asks first; the songs leave the playlist when the dialog is confirmed
function openRemove() {
    isRemoveOpen.value = true;
}

//The songs leave the playlist of the page and stay in the library
async function confirmRemove() {
    const ids = [...selection.ids];
    isRemoving.value = true;
    try {
        await removePlaylistSongs(currentPlaylist.value.id, ids);
        selection.clear();
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isRemoving.value = false;
    }
    isRemoveOpen.value = false;
}

//The songs leave the queue of the radio of the page and stay in the library; the queue is read again when the WS says so
async function confirmRemoveRadio() {
    const ids = [...selection.ids];
    isRemovingRadio.value = true;
    try {
        await removeRadioSongs(currentRadio.value.id, ids);
        selection.clear();
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isRemovingRadio.value = false;
    }
    isRemoveRadioOpen.value = false;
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
});
</script>
