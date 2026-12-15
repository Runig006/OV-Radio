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
                type="button"
                class="btn btn-secondary"
                :disabled="isBusy"
                :title="t('app.selection.selectAll')"
                :aria-label="t('app.selection.selectAll')"
                @click="selection.selectAll(selection.listIds)"
            >
                <i class="fa-solid fa-list-check" aria-hidden="true"></i>
                <span class="label">{{ t('app.selection.selectAll') }}</span>
            </button>
            <button
                v-if="canManage"
                type="button"
                class="btn btn-secondary"
                :disabled="isBusy || editIds.length === 0"
                :title="t('app.selection.edit')"
                :aria-label="t('app.selection.edit')"
                @click="isEditorOpen = true"
            >
                <i class="fa-solid fa-pen" aria-hidden="true"></i>
                <span class="label">{{ t('app.selection.edit') }}</span>
            </button>
            <button
                v-if="canAddToPlaylist"
                type="button"
                class="btn btn-secondary"
                :disabled="isBusy"
                :title="t('playlistsongs.addButton')"
                :aria-label="t('playlistsongs.addButton')"
                @click="isPlaylistOpen = true"
            >
                <i class="fa-solid fa-list-ul" aria-hidden="true"></i>
                <span class="label">{{ t('playlistsongs.addButton') }}</span>
            </button>
            <button
                v-if="canManage && keepIds.length > 0"
                type="button"
                class="btn btn-secondary"
                :disabled="isBusy"
                :title="t('app.selection.keep')"
                :aria-label="t('app.selection.keep')"
                @click="keep"
            >
                <i class="fa-solid fa-thumbtack" aria-hidden="true"></i>
                <span class="label">{{ t('app.selection.keep') }}</span>
            </button>
            <button
                v-if="canDownload && retryIds.length > 0"
                type="button"
                class="btn btn-primary"
                :disabled="isBusy"
                :title="t('app.selection.retry')"
                :aria-label="t('app.selection.retry')"
                @click="retry"
            >
                <i class="fa-solid fa-rotate" aria-hidden="true"></i>
                <span class="label">{{ t('app.selection.retry') }}</span>
            </button>
            <button
                v-if="canRemoveFromPlaylist"
                type="button"
                class="btn btn-danger"
                :disabled="isBusy"
                :title="t('playlistsongs.removeButton')"
                :aria-label="t('playlistsongs.removeButton')"
                @click="openRemove"
            >
                <i class="fa-solid fa-minus" aria-hidden="true"></i>
                <span class="label">{{ t('playlistsongs.removeButton') }}</span>
            </button>
            <button
                v-if="canManage && deleteIds.length > 0"
                type="button"
                class="btn btn-danger"
                :disabled="isBusy"
                :title="t('app.selection.delete')"
                :aria-label="t('app.selection.delete')"
                @click="openDelete"
            >
                <i class="fa-solid fa-trash" aria-hidden="true"></i>
                <span class="label">{{ t('app.selection.delete') }}</span>
            </button>
            <button
                type="button"
                class="btn btn-secondary"
                :title="t('app.selection.clear')"
                :aria-label="t('app.selection.clear')"
                @click="selection.clear()"
            >
                <i class="fa-solid fa-xmark" aria-hidden="true"></i>
                <span class="label">{{ t('app.selection.clear') }}</span>
            </button>
        </div>
        <p v-if="actionError !== null" class="problem">
            {{ getApiErrorText(actionError) }}
        </p>
    </div>

    <!-- Outside the bar: an open dialog stays up when the selection empties -->
    <SongBatchEditor v-model="isEditorOpen" :song-ids="selection.ids" />
    <AddToPlaylistDialog v-model="isPlaylistOpen" :song-ids="selection.ids" />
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
        <ul v-if="deleteProblems.length > 0" class="selection-problems">
            <li v-for="problem in deleteProblems" :key="problem.key">{{ problem.title }}: {{ problem.reason }}</li>
        </ul>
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
import { INVALID_DATA_STATUS } from '../api/client.js';
import { removePlaylistSongs } from '../api/playlists.js';
import { deleteSongs, keepSongs, retrySongs } from '../api/songs.js';
import { SONG_STATUS } from '../songStatus.js';
import { useAuthStore } from '../stores/auth.js';
import { useSongsStore } from '../stores/entities.js';
import { useSongSelectionStore } from '../stores/songSelection.js';
import { usePlaylistsStore } from '../stores/playlists.js';
import { useSongWindowStore } from '../stores/songWindow.js';
import { getApiErrorText } from '../errorTexts.js';

//The statuses each action works on
const EDIT_STATUSES = [SONG_STATUS.READY, SONG_STATUS.ALTERED];
const RETRY_STATUSES = [SONG_STATUS.FAILED, SONG_STATUS.TAG_FAILED];
const DELETE_STATUSES = [SONG_STATUS.READY, SONG_STATUS.ALTERED, SONG_STATUS.FAILED, SONG_STATUS.TAG_FAILED];
//The codes the API gives a song it cannot delete; each one has its text
const DELETE_ERRORS = ['in_playlist', 'busy', 'no_file'];

const { t } = useI18n();
const route = useRoute();
const auth = useAuthStore();
const selection = useSongSelectionStore();
const songWindow = useSongWindowStore();
const songs = useSongsStore();
const playlists = usePlaylistsStore();
const isPlaylistOpen = ref(false);
const isRemoveOpen = ref(false);
const isRemoving = ref(false);
const removeError = ref(null);
const isBusy = ref(false);
const actionError = ref(null);
const isEditorOpen = ref(false);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const deleteProblems = ref([]);
const deleteError = ref(null);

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
    return playlists.playlistsById[route.params.id];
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

const canDownload = computed(function () {
    return auth.can('downloads.manage');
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

const editIds = computed(function () {
    return idsWhere(isEditable);
});

const keepIds = computed(function () {
    return idsWhere(isTemporary);
});

const retryIds = computed(function () {
    return idsWhere(isRetryable);
});

const deleteIds = computed(function () {
    return idsWhere(isDeletable);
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

function isEditable(row) {
    return EDIT_STATUSES.includes(row.status);
}

function isTemporary(row) {
    return row.expires_at !== null;
}

function isRetryable(row) {
    return RETRY_STATUSES.includes(row.status);
}

function isDeletable(row) {
    return DELETE_STATUSES.includes(row.status);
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

//The songs the API answers go into the store at once; the events socket brings the rest
async function keep() {
    const ids = keepIds.value;
    await runRequest(async function () {
        const answer = await keepSongs(ids);
        songs.put(answer);
    });
}

async function retry() {
    const ids = retryIds.value;
    await runRequest(async function () {
        const answer = await retrySongs(ids);
        songs.put(answer);
    });
}

//Asks first; the songs go when the dialog is confirmed
function openDelete() {
    deleteProblems.value = [];
    deleteError.value = null;
    isDeleteOpen.value = true;
}

//The files go to the trash; the selection clears and the song.deleted events take the songs out of the lists
async function confirmDelete() {
    const ids = deleteIds.value;
    isDeleting.value = true;
    deleteProblems.value = [];
    deleteError.value = null;
    try {
        await deleteSongs(ids);
    } catch (error) {
        showDeleteError(error, ids);
        return;
    } finally {
        isDeleting.value = false;
    }
    isDeleteOpen.value = false;
    selection.clear();
}

//A 422 names each song that cannot go, by its place in the ids sent: "Song title: reason"; anything else as it is
function showDeleteError(error, ids) {
    if (error.statusCode !== INVALID_DATA_STATUS) {
        deleteError.value = error;
        return;
    }
    const problems = [];
    for (const key of Object.keys(error.errors)) {
        const parts = key.split('.');
        const song = songs.byId[ids[Number(parts[1])]];
        problems.push({
            key: key,
            title: song === undefined ? key : song.title,
            reason: reasonOf(error.errors[key])
        });
    }
    if (problems.length === 0) {
        deleteError.value = error;
        return;
    }
    deleteProblems.value = problems;
}

//The codes with their text; another code is shown as it is
function reasonOf(code) {
    if (DELETE_ERRORS.includes(code)) {
        return t('app.songWindow.deleteErrors.' + code);
    }
    return code;
}

//Asks first; the songs leave the playlist when the dialog is confirmed
function openRemove() {
    removeError.value = null;
    isRemoveOpen.value = true;
}

//The songs leave the playlist of the page and stay in the library; the page takes the playlist again from the API
async function confirmRemove() {
    const playlistId = Number(route.params.id);
    const ids = [...selection.ids];
    isRemoving.value = true;
    removeError.value = null;
    try {
        await removePlaylistSongs(playlistId, ids);
        selection.clear();
        await playlists.loadPlaylist(playlistId);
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
