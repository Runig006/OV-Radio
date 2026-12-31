<template>
    <aside
        v-if="song !== null"
        class="song-window"
        :class="'on-' + activeTab"
        :aria-label="song.title"
    >
        <IconButton
            class="close"
            icon="xmark"
            :label="t('app.songWindow.close')"
            is-icon-only
            @click="windowStore.close"
        />
        <button
            v-if="canSelect"
            type="button"
            class="pick"
            :class="{ checked: isPicked }"
            role="checkbox"
            :aria-checked="isPicked ? 'true' : 'false'"
            :aria-label="isPicked ? t('app.songWindow.unselect') : t('app.songWindow.select')"
            :title="isPicked ? t('app.songWindow.unselect') : t('app.songWindow.select')"
            @click="toggleSelected"
        >
            <span class="tick" aria-hidden="true"></span>
        </button>
        <span class="cover">
            <template v-if="cover !== null">
                <img
                    class="backdrop"
                    :class="{ loaded: isCoverLoaded }"
                    :src="cover"
                    alt=""
                    aria-hidden="true"
                    loading="lazy"
                    decoding="async"
                >
                <img :src="cover" alt="" @load="isCoverLoaded = true">
            </template>
            <span v-else class="ov-record"></span>
        </span>
        <div class="titles">
            <h2 class="title">{{ song.title }}</h2>
            <p class="artists">
                <template v-for="(artist, index) in artists" :key="artist.id">
                    <span v-if="index > 0">, </span>
                    <router-link :to="{ name: 'library-artist', params: { id: artist.id } }" @click="windowStore.close">
                        {{ artist.name }}
                    </router-link>
                </template>
                <span v-if="artists.length === 0">{{ t('app.library.unknownArtist') }}</span>
            </p>
            <p class="meta">
                <router-link
                    v-if="album !== null"
                    :to="{ name: 'library-album', params: { id: album.id } }"
                    @click="windowStore.close"
                >
                    {{ album.name }}
                </router-link>
                <span v-else>{{ t('app.songWindow.single') }}</span>
                <span v-if="year !== null"> · {{ year }}</span>
                <span v-if="positionText !== null"> · {{ positionText }}</span>
            </p>
            <p v-if="genres.length > 0" class="meta">
                <template v-for="(genre, index) in genres" :key="genre.id">
                    <span v-if="index > 0">, </span>
                    <router-link :to="{ name: 'library-genre', params: { id: genre.id } }" @click="windowStore.close">
                        {{ genre.name }}
                    </router-link>
                </template>
            </p>
        </div>
        <TabStrip v-model="activeTab" :options="tabOptions" />

        <SongDataTab :song="song" />
        <SongPlaylistsTab v-if="activeTab === 'playlists'" :song-id="song.id" @leave="windowStore.close" />
        <SongModulesTab v-if="activeTab === 'modules'" :song="song" :can-clean="canEdit" @leave="windowStore.close" />

        <div v-if="hasActions" class="actions">
            <template v-if="canManageTrash">
                <IconButton
                    icon="trash-can-arrow-up"
                    :label="t('app.songWindow.restore')"
                    :is-busy="isRestoring"
                    @click="restore"
                />
                <IconButton
                    icon="trash"
                    variant="danger"
                    :label="t('app.songWindow.deleteForGood')"
                    @click="isDeleteForGoodOpen = true"
                />
            </template>
            <ActionTiles :groups="actionGroups" />
            <IconButton
                v-if="canDelete"
                icon="trash"
                variant="danger"
                :label="t('app.songWindow.delete')"
                @click="isDeleteOpen = true"
            />
        </div>
    </aside>
    <!-- The dialogs are outside the window: its styles and its clicks do not reach them -->
    <SongEditor v-if="song !== null" v-model="isEditorOpen" :song="song" />
    <ScrapeDialog v-if="song !== null" v-model="isScrapeOpen" :song-ids="[song.id]" />
    <RedownloadDialog v-if="song !== null" v-model="isRedownloadOpen" :song-ids="[song.id]" />
    <AddToPlaylistDialog v-if="song !== null" v-model="isPlaylistOpen" :song-ids="[song.id]" />
    <AddToRadioDialog v-if="song !== null" v-model="isRadioOpen" :filter="songFilter" :count="1" />
    <FindDialog v-if="song !== null" v-model="isFindOpen" :song="song" />
    <SongCutDialog v-if="song !== null" v-model="isCutOpen" :song="song" />
    <SongGainDialog v-if="song !== null" v-model="isGainOpen" :song="song" />
    <ConfirmDialog
        v-if="song !== null"
        v-model="isDeleteOpen"
        :title="t('app.songWindow.deleteTitle', { title: song.title })"
        :text="t('app.songWindow.deleteText')"
        :confirm-text="t('app.songWindow.confirmDelete')"
        icon="trash"
        :is-busy="isDeleting"
        @confirm="confirmDelete"
    />
    <ConfirmDialog
        v-if="song !== null"
        v-model="isDeleteForGoodOpen"
        :title="t('app.songWindow.deleteForGoodTitle', { title: song.title })"
        :text="t('app.songWindow.deleteForGoodText')"
        :confirm-text="t('app.songWindow.confirmDeleteForGood')"
        icon="trash"
        :is-busy="isDeletingForGood"
        @confirm="confirmDeleteForGood"
    />
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute } from 'vue-router';
import { INFO_STATUS } from '../infoStatus.js';
import { SONG_STATUS } from '../songStatus.js';
import { CATALOG_FILE_STATUSES } from '../fileStatus.js';
import { deleteSongsForGood, prepareSongsDownload, restoreSongs, songsDownloadUrl } from '../api/songs.js';
import { useBusyRequest } from '../composables/useBusyRequest.js';
import ConfirmDialog from './ConfirmDialog.vue';
import IconButton from './IconButton.vue';
import SongDataTab from './SongDataTab.vue';
import SongModulesTab from './SongModulesTab.vue';
import SongPlaylistsTab from './SongPlaylistsTab.vue';
import TabStrip from './TabStrip.vue';
import SongEditor from './SongEditor.vue';
import ScrapeDialog from './ScrapeDialog.vue';
import RedownloadDialog from './RedownloadDialog.vue';
import AddToPlaylistDialog from './AddToPlaylistDialog.vue';
import AddToRadioDialog from './AddToRadioDialog.vue';
import FindDialog from './FindDialog.vue';
import SongCutDialog from './SongCutDialog.vue';
import SongGainDialog from './SongGainDialog.vue';
import ActionTiles from './ActionTiles.vue';
import { getSongCover, useAlbumsStore, useArtistsStore, useGenresStore, useSongsStore } from '../stores/library.js';
import { useSongWindowStore } from '../stores/songWindow.js';
import { useSongSelectionStore } from '../stores/songSelection.js';
import { useAuthStore } from '../stores/auth.js';
import { useToastStore } from '../stores/toasts.js';

//Statuses the delete button shows on
const DELETE_STATUSES = [
    SONG_STATUS.READY,
    SONG_STATUS.FAILED,
    SONG_STATUS.TAG_FAILED,
    SONG_STATUS.TAG_UNSURE,
    SONG_STATUS.MISSING
];

const { t } = useI18n();
const route = useRoute();
const windowStore = useSongWindowStore();
const selection = useSongSelectionStore();
const songs = useSongsStore();
const albums = useAlbumsStore();
const artistsStore = useArtistsStore();
const genresStore = useGenresStore();
const toasts = useToastStore();
//The tab shown; a new song starts on the data
const activeTab = ref('data');
const auth = useAuthStore();
const isEditorOpen = ref(false);
const isDeleteOpen = ref(false);
const { isBusy: isDeleting, run: runDelete } = useBusyRequest();
const isDeleteForGoodOpen = ref(false);
const { isBusy: isDeletingForGood, run: runDeleteForGood } = useBusyRequest();
const { isBusy: isRestoring, run: runRestore } = useBusyRequest();
const { isBusy: isMarking, run: runMarking } = useBusyRequest();
const isCoverLoaded = ref(false);
const isScrapeOpen = ref(false);
const isRedownloadOpen = ref(false);
const isPlaylistOpen = ref(false);
const isRadioOpen = ref(false);
const { isBusy: isKeeping, run: runKeeping } = useBusyRequest();
const { isBusy: isDownloading, run: runDownload } = useBusyRequest();
const isFindOpen = ref(false);
const isCutOpen = ref(false);
const isGainOpen = ref(false);

const song = computed(function () {
    if (windowStore.songId === null) {
        return null;
    }
    return songs.byId[windowStore.songId] ?? null;
});

//The song as the list filter of the songs
const songFilter = computed(function () {
    return {
        filters: {
            ids: [song.value.id]
        }
    };
});

const album = computed(function () {
    if (song.value === null || song.value.album_id === null) {
        return null;
    }
    return albums.byId[song.value.album_id] ?? null;
});

//Its own picture, else its album's; null while no song is open
const cover = computed(function () {
    if (song.value === null) {
        return null;
    }
    return getSongCover(song.value);
});

const artists = computed(function () {
    return rowsOf(artistsStore.byId, song.value.artist_ids);
});

const genres = computed(function () {
    return rowsOf(genresStore.byId, song.value.genre_ids);
});

const year = computed(function () {
    return album.value?.year ?? null;
});

const positionText = computed(function () {
    const value = song.value;
    if (value.track === null) {
        return null;
    }
    if (value.disc !== null && value.disc > 1) {
        return t('app.songWindow.discTrack', { disc: value.disc, track: value.track });
    }
    return t('app.songWindow.track', { track: value.track });
});

//A song in the trash only has Restore and Delete permanently; the rest of the actions are for the ones outside it
const isInTrash = computed(function () {
    return song.value.deleted_at !== null && song.value.deleted_at !== undefined;
});

//Who edits the library changes a song outside the trash, and restores or deletes for good one in it
const canEdit = computed(function () {
    return auth.canEditLibrary && !isInTrash.value;
});

const canManageTrash = computed(function () {
    return auth.canEditLibrary && isInTrash.value;
});

//Anyone can be an editor of a playlist shared with them: the dialog lists the ones the user edits
const canAddToPlaylist = computed(function () {
    return auth.can('library.view') && !isInTrash.value;
});

//Every radio is the user's own: whoever sees the library can add a song to one
const canAddToRadio = computed(function () {
    return auth.can('library.view') && !isInTrash.value;
});

//A temporary song of a radio can be kept for good: it has no expiry any more
const isTemporary = computed(function () {
    return song.value.expires_at !== null && song.value.expires_at !== undefined;
});

const canKeep = computed(function () {
    return canEdit.value && isTemporary.value;
});

const canDelete = computed(function () {
    return canEdit.value && DELETE_STATUSES.includes(song.value.status);
});

//Only a file that is in the catalog is cut, or has its gain set by ear
const canCut = computed(function () {
    return canEdit.value && CATALOG_FILE_STATUSES.includes(song.value.file_status);
});

//Whoever sees the library keeps a copy of a song that has its file in the catalog
const canDownload = computed(function () {
    return !isInTrash.value && CATALOG_FILE_STATUSES.includes(song.value.file_status);
});

//A person marks a song as ready when it is not tagged yet, e.g. one the module did not know
const canMarkTagged = computed(function () {
    return canEdit.value && song.value.info_status !== INFO_STATUS.TAGGED;
});

//The actions of the tab as tiles, in groups: where it goes, its data, its file. Restore and the deletes stay as keys
//under them
const actionGroups = computed(function () {
    const addActions = [];
    const dataActions = [];
    const fileActions = [];
    if (canAddToPlaylist.value) {
        addActions.push(buildDialogAction('playlist', 'list-ul', t('playlistsongs.addButton'), isPlaylistOpen));
    }
    if (canAddToRadio.value) {
        addActions.push(buildDialogAction('radio', 'tower-broadcast', t('radios.addButton'), isRadioOpen));
    }
    if (canEdit.value) {
        dataActions.push(buildDialogAction('edit', 'pen', t('app.songWindow.edit'), isEditorOpen));
        dataActions.push(buildDialogAction('scrape', 'magnifying-glass', t('app.songWindow.scrape'), isScrapeOpen));
        dataActions.push(buildDialogAction('find', 'list-check', t('app.songWindow.find'), isFindOpen));
    }
    if (canMarkTagged.value) {
        const markAction = {
            key: 'markTagged',
            icon: 'check',
            label: t('app.songWindow.tiles.markTagged'),
            title: t('app.songWindow.markTagged'),
            isBusy: isMarking.value,
            run: markTagged
        };
        dataActions.push(markAction);
    }
    if (canKeep.value) {
        const keepAction = {
            key: 'keep',
            icon: 'thumbtack',
            label: t('app.songWindow.tiles.keep'),
            title: t('app.songWindow.keep'),
            isBusy: isKeeping.value,
            run: keep
        };
        fileActions.push(keepAction);
    }
    if (canEdit.value) {
        const redownloadTitle = t('app.songWindow.redownload');
        fileActions.push(buildDialogAction('redownload', 'cloud-arrow-down', redownloadTitle, isRedownloadOpen));
    }
    if (canCut.value) {
        fileActions.push(buildDialogAction('cut', 'scissors', t('app.songWindow.cut'), isCutOpen));
        fileActions.push(buildDialogAction('gain', 'volume-high', t('app.songWindow.gain'), isGainOpen));
    }
    if (canDownload.value) {
        const downloadAction = {
            key: 'download',
            icon: 'download',
            label: t('app.songWindow.tiles.download'),
            title: t('app.songWindow.download'),
            isBusy: isDownloading.value,
            run: download
        };
        fileActions.push(downloadAction);
    }
    return [
        { key: 'add', title: t('app.songWindow.groups.add'), actions: addActions },
        { key: 'data', title: t('app.songWindow.groups.data'), actions: dataActions },
        { key: 'file', title: t('app.songWindow.groups.file'), actions: fileActions }
    ];
});

//A tile that opens one of the dialogs of the window; its short name is the one of the tiles
function buildDialogAction(key, icon, title, openFlag) {
    return {
        key: key,
        icon: icon,
        label: t('app.songWindow.tiles.' + key),
        title: title,
        run: function () {
            openFlag.value = true;
        }
    };
}

//A window of a list can pick its song
const canSelect = computed(function () {
    return windowStore.listing !== null;
});

//Whether the song is in the selection; no song open means not picked
const isPicked = computed(function () {
    return song.value !== null && selection.has(song.value.id);
});

const hasActions = computed(function () {
    return canEdit.value || canAddToPlaylist.value || canAddToRadio.value || canDownload.value || canManageTrash.value;
});

const tabOptions = computed(function () {
    const options = [];
    for (const value of ['data', 'playlists', 'modules']) {
        options.push({ value: value, label: t('app.songWindow.tabs.' + value) });
    }
    if (hasActions.value) {
        options.push({ value: 'actions', label: t('app.songWindow.tabs.actions'), className: 'actions-tab' });
    }
    return options;
});

//The dialogs of the window: Escape in one of them closes only that dialog
const dialogFlags = [
    isEditorOpen,
    isDeleteOpen,
    isDeleteForGoodOpen,
    isScrapeOpen,
    isRedownloadOpen,
    isPlaylistOpen,
    isRadioOpen,
    isFindOpen,
    isCutOpen,
    isGainOpen
];

//Another song starts on the data tab
watch(function () {
    return windowStore.songId;
}, function () {
    activeTab.value = 'data';
});

//A new picture is tried again from scratch
watch(cover, function () {
    isCoverLoaded.value = false;
});

//Another page: the window was about the old one
watch(function () {
    return route.fullPath;
}, function () {
    windowStore.close();
});

onMounted(function () {
    document.addEventListener('keydown', closeOnEscape);
});

onBeforeUnmount(function () {
    document.removeEventListener('keydown', closeOnEscape);
});

function closeOnEscape(event) {
    for (const flag of dialogFlags) {
        if (flag.value) {
            return;
        }
    }
    if (event.key === 'Escape') {
        windowStore.close();
    }
}

//The song goes; the window closes
async function confirmDelete() {
    const isDone = await runDelete(function () {
        return songs.remove([song.value.id]);
    });
    if (isDone) {
        isDeleteOpen.value = false;
        windowStore.close();
    }
}

//The song is prepared on the backend and the browser goes to the ticket, which saves its file
function download() {
    const filter = songFilter.value;
    runDownload(async function () {
        const answer = await prepareSongsDownload(filter);
        window.location.assign(songsDownloadUrl(answer.ticket));
    });
}

//The song is downloaded again when a module can, and leaves the trash; if none can it stays there. The window closes
function restore() {
    runRestore(async function () {
        const answer = await restoreSongs([song.value.id]);
        if (answer.restored.length === 0) {
            toasts.showSuccess(t('app.songWindow.notRestored'));
            return;
        }
        //It leaves the trash list at once
        songs.forget(answer.restored[0]);
        toasts.showSuccess(t('app.songWindow.restored'));
        windowStore.close();
    });
}

//The song is gone for good; the window closes
async function confirmDeleteForGood() {
    const id = song.value.id;
    const isDone = await runDeleteForGood(async function () {
        await deleteSongsForGood([id]);
        songs.forget(id);
    });
    if (isDone) {
        isDeleteForGoodOpen.value = false;
        windowStore.close();
    }
}

//The song has no expiry any more
function keep() {
    runKeeping(function () {
        return songs.save([{ id: song.value.id, expires_at: null }]);
    });
}

//The song is saved as tagged by hand
function markTagged() {
    runMarking(function () {
        return songs.save([{ id: song.value.id, info_status: INFO_STATUS.TAGGED }]);
    });
}

//Picks or unpicks the song, then the window closes
function toggleSelected() {
    selection.toggle(song.value.id, windowStore.listing);
    windowStore.close();
}

//The rows of the ids the store has, in the order of the ids
function rowsOf(byId, ids) {
    const rows = [];
    for (const id of ids) {
        if (byId[id] !== undefined) {
            rows.push(byId[id]);
        }
    }
    return rows;
}
</script>
