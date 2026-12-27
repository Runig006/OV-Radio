<template>
    <aside
        v-if="song !== null"
        class="song-window"
        :class="'on-' + activeTab"
        :aria-label="song.title"
    >
        <button type="button" class="btn btn-secondary btn-icon close" :title="t('app.songWindow.close')" @click="windowStore.close">
            <i class="fa-solid fa-xmark" aria-hidden="true"></i>
        </button>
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
                <router-link v-if="album !== null" :to="{ name: 'library-album', params: { id: album.id } }" @click="windowStore.close">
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
        <div class="tabs" role="tablist">
            <button
                type="button"
                role="tab"
                class="tab"
                :class="{ current: activeTab === 'data' }"
                :aria-selected="activeTab === 'data' ? 'true' : 'false'"
                @click="activeTab = 'data'"
            >
                {{ t('app.songWindow.tabs.data') }}
            </button>
            <button
                type="button"
                role="tab"
                class="tab"
                :class="{ current: activeTab === 'playlists' }"
                :aria-selected="activeTab === 'playlists' ? 'true' : 'false'"
                @click="activeTab = 'playlists'"
            >
                {{ t('app.songWindow.tabs.playlists') }}
            </button>
            <button
                type="button"
                role="tab"
                class="tab"
                :class="{ current: activeTab === 'modules' }"
                :aria-selected="activeTab === 'modules' ? 'true' : 'false'"
                @click="activeTab = 'modules'"
            >
                {{ t('app.songWindow.tabs.modules') }}
            </button>
            <button
                v-if="hasActions"
                type="button"
                role="tab"
                class="tab actions-tab"
                :class="{ current: activeTab === 'actions' }"
                :aria-selected="activeTab === 'actions' ? 'true' : 'false'"
                @click="activeTab = 'actions'"
            >
                {{ t('app.songWindow.tabs.actions') }}
            </button>
        </div>

        <div class="tab-data">
            <dl class="facts">
                <div v-if="song.duration !== null" class="fact">
                    <dt>{{ t('app.songWindow.duration') }}</dt>
                    <dd>{{ formatDuration(song.duration) }}</dd>
                </div>
                <div v-if="song.size !== null" class="fact">
                    <dt>{{ t('app.songWindow.size') }}</dt>
                    <dd>{{ formatSize(song.size) }}</dd>
                </div>
                <div v-if="qualityText !== ''" class="fact wide">
                    <dt>{{ t('app.songWindow.quality') }}</dt>
                    <dd>{{ qualityText }}</dd>
                </div>
                <div v-if="loudnessText !== null" class="fact wide">
                    <dt>{{ t('app.songWindow.loudness') }}</dt>
                    <dd>{{ loudnessText }}</dd>
                </div>
                <div class="fact">
                    <dt>{{ t('app.songWindow.added') }}</dt>
                    <dd>{{ formatDate(song.created_at) }}</dd>
                </div>
                <div v-if="isTemporary" class="fact">
                    <dt>{{ t('app.songWindow.expiresAt') }}</dt>
                    <dd>{{ formatApiDateTime(song.expires_at, locale) }}</dd>
                </div>
                <div v-if="isInTrash" class="fact">
                    <dt>{{ t('app.songWindow.deletedAt') }}</dt>
                    <dd>{{ formatDate(song.deleted_at) }}</dd>
                </div>
                <div class="fact">
                    <dt>{{ t('app.songWindow.fileStatus') }}</dt>
                    <dd>{{ fileStatusText }}</dd>
                </div>
                <div class="fact">
                    <dt>{{ t('app.songWindow.infoStatus') }}</dt>
                    <dd>{{ infoStatusText }}</dd>
                </div>
                <div v-if="song.block_meta" class="fact">
                    <dt>{{ t('app.songWindow.blockMeta') }}</dt>
                    <dd>{{ t('app.songWindow.blocked') }}</dd>
                </div>
            </dl>
            <ExternalLinks class="links" :external-ids="song.external_ids" />
        </div>

        <div v-if="activeTab === 'playlists'" class="tab-playlists">
            <AppLoading v-if="playlistsListing.total === null && playlistsListing.error === null" />
            <p v-else-if="playlistsListing.total === 0" class="message">{{ t('app.songWindow.noPlaylists') }}</p>
            <template v-else>
                <router-link
                    v-for="playlist in songPlaylists"
                    :key="playlist.id"
                    :to="{ name: 'playlist', params: { id: playlist.id } }"
                    class="playlist-row"
                    @click="windowStore.close"
                >
                    {{ playlist.name }}
                </router-link>
                <InfiniteScroll
                    :disabled="!listings.hasMore(SONG_PLAYLISTS_KEY) || playlistsListing.error !== null"
                    :loading="playlistsListing.isLoading"
                    @load-more="listings.loadMore(SONG_PLAYLISTS_KEY)"
                />
            </template>
        </div>

        <div v-if="activeTab === 'modules'" class="tab-modules">
            <p v-if="song.info_status === INFO_STATUS.PENDING" class="message">{{ t('app.songWindow.modulesWaiting') }}</p>
            <p v-else-if="!hasModuleComments" class="message">{{ t('app.songWindow.noModuleComments') }}</p>
            <section v-for="note in moduleNotes" :key="note.name" class="module-note">
                <h3 class="module-name">{{ note.label }}</h3>
                <p class="module-comment">{{ note.comment }}</p>
                <router-link :to="{ name: 'logs', query: { file: note.name + LOG_SUFFIX } }" class="module-log" @click="windowStore.close">
                    <i class="fa-solid fa-file-lines" aria-hidden="true"></i> {{ t('app.songWindow.tagHint.log', { module: note.label }) }}
                </router-link>
            </section>
            <button
                v-if="canCleanComments"
                type="button"
                class="btn btn-secondary"
                :class="{ loading: isCleaning }"
                :disabled="isCleaning"
                @click="cleanComments"
            >
                <i class="fa-solid fa-broom" aria-hidden="true"></i> {{ t('app.songWindow.cleanComments') }}
            </button>
        </div>

        <div v-if="hasActions" class="actions">
            <button
                v-if="canRestore"
                type="button"
                class="btn btn-secondary"
                :class="{ loading: isRestoring }"
                :disabled="isRestoring"
                @click="restore"
            >
                <i class="fa-solid fa-trash-can-arrow-up" aria-hidden="true"></i> {{ t('app.songWindow.restore') }}
            </button>
            <button v-if="canDeleteForGood" type="button" class="btn btn-danger" @click="isDeleteForGoodOpen = true">
                <i class="fa-solid fa-trash" aria-hidden="true"></i> {{ t('app.songWindow.deleteForGood') }}
            </button>
            <ActionTiles :groups="actionGroups" />
            <button v-if="canDelete" type="button" class="btn btn-danger" @click="openDelete">
                <i class="fa-solid fa-trash" aria-hidden="true"></i> {{ t('app.songWindow.delete') }}
            </button>
        </div>
    </aside>
    <!-- The dialogs are outside the window: its styles and its clicks do not reach them -->
    <SongEditor v-if="song !== null" v-model="isEditorOpen" :song="song" />
    <ScrapeDialog v-if="song !== null" v-model="isScrapeOpen" :song-ids="[song.id]" />
    <RedownloadDialog v-if="song !== null" v-model="isRedownloadOpen" :song-ids="[song.id]" />
    <AddToPlaylistDialog v-if="song !== null" v-model="isPlaylistOpen" :song-ids="[song.id]" />
    <AddToRadioDialog v-if="song !== null" v-model="isRadioOpen" :song-ids="[song.id]" />
    <FindDialog v-if="song !== null" v-model="isFindOpen" :song="song" />
    <SongCutDialog v-if="song !== null" v-model="isCutOpen" :song="song" />
    <SongGainDialog v-if="song !== null" v-model="isGainOpen" :song="song" />
    <AppDialog
        v-if="song !== null"
        v-model="isDeleteOpen"
        :title="t('app.songWindow.deleteTitle', { title: song.title })"
    >
        <p>{{ t('app.songWindow.deleteText') }}</p>
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="isDeleteOpen = false">
                {{ t('app.songWindow.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-danger"
                :class="{ loading: isDeleting }"
                :disabled="isDeleting"
                @click="confirmDelete"
            >
                <i class="fa-solid fa-trash" aria-hidden="true"></i> {{ t('app.songWindow.confirmDelete') }}
            </button>
        </template>
    </AppDialog>
    <AppDialog
        v-if="song !== null"
        v-model="isDeleteForGoodOpen"
        :title="t('app.songWindow.deleteForGoodTitle', { title: song.title })"
    >
        <p>{{ t('app.songWindow.deleteForGoodText') }}</p>
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="isDeleteForGoodOpen = false">
                {{ t('app.songWindow.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-danger"
                :class="{ loading: isDeletingForGood }"
                :disabled="isDeletingForGood"
                @click="confirmDeleteForGood"
            >
                <i class="fa-solid fa-trash" aria-hidden="true"></i> {{ t('app.songWindow.confirmDeleteForGood') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute } from 'vue-router';
import { INFO_STATUS } from '../infoStatus.js';
import { SONG_STATUS } from '../songStatus.js';
import { CATALOG_FILE_STATUSES } from '../fileStatus.js';
import { deleteSongsForGood, restoreSongs, songsDownloadUrl } from '../api/songs.js';
import { moduleLabel } from '../i18n.js';
import { formatApiDateTime } from '../utils.js';
import AppLoading from './AppLoading.vue';
import ExternalLinks from './ExternalLinks.vue';
import AppDialog from './AppDialog.vue';
import SongEditor from './SongEditor.vue';
import ScrapeDialog from './ScrapeDialog.vue';
import RedownloadDialog from './RedownloadDialog.vue';
import AddToPlaylistDialog from './AddToPlaylistDialog.vue';
import AddToRadioDialog from './AddToRadioDialog.vue';
import FindDialog from './FindDialog.vue';
import SongCutDialog from './SongCutDialog.vue';
import SongGainDialog from './SongGainDialog.vue';
import InfiniteScroll from './InfiniteScroll.vue';
import ActionTiles from './ActionTiles.vue';
import { getSongCover, useAlbumsStore, useArtistsStore, useGenresStore, useSongsStore } from '../stores/library.js';
import { useListingsStore } from '../stores/listings.js';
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
//The listing of the playlists the song is in
const SONG_PLAYLISTS_KEY = 'song-playlists';
//The log of a module is the file of its name
const LOG_SUFFIX = '.log';
//ReplayGain 2.0 measures the gain against this loudness
const REPLAYGAIN_REFERENCE_LUFS = -18;

const { t, locale } = useI18n();
const route = useRoute();
const windowStore = useSongWindowStore();
const selection = useSongSelectionStore();
const songs = useSongsStore();
const albums = useAlbumsStore();
const artistsStore = useArtistsStore();
const genresStore = useGenresStore();
const listings = useListingsStore();
const toasts = useToastStore();
//The tab shown; a new song starts on the data
const activeTab = ref('data');
const auth = useAuthStore();
const isEditorOpen = ref(false);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const isDeleteForGoodOpen = ref(false);
const isDeletingForGood = ref(false);
const isRestoring = ref(false);
const isMarking = ref(false);
const isCoverLoaded = ref(false);
const isScrapeOpen = ref(false);
const isRedownloadOpen = ref(false);
const isPlaylistOpen = ref(false);
const isRadioOpen = ref(false);
const isKeeping = ref(false);
const isFindOpen = ref(false);
const isCutOpen = ref(false);
const isGainOpen = ref(false);
const isCleaning = ref(false);

const song = computed(function () {
    if (windowStore.songId === null) {
        return null;
    }
    return songs.byId[windowStore.songId] ?? null;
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

const qualityText = computed(function () {
    const value = song.value;
    const parts = [];
    if (value.bit_rate !== null) {
        parts.push(t('app.songWindow.bitRate', { rate: value.bit_rate }));
    }
    if (value.sampling_rate !== null) {
        parts.push(t('app.songWindow.samplingRate', { rate: value.sampling_rate }));
    }
    if (value.channel_count !== null) {
        parts.push(t('app.songWindow.channels', { count: value.channel_count }, value.channel_count));
    }
    return parts.join(' · ');
});

//The loudness the module measured and the gain that brings it to the reference; null until it is measured
const loudnessText = computed(function () {
    const gain = song.value.replaygain_track_gain;
    if (gain === null || gain === undefined) {
        return null;
    }
    const lufs = REPLAYGAIN_REFERENCE_LUFS - Number(gain);
    return t('app.songWindow.loudnessValue', {
        lufs: formatDecibels(lufs, 'auto'),
        gain: formatDecibels(Number(gain), 'exceptZero')
    });
});

//What each module said of the song, under the name the texts give the module
const moduleNotes = computed(function () {
    const notes = [];
    if (song.value === null) {
        return notes;
    }
    const comments = song.value.module_comments ?? {};
    for (const name of Object.keys(comments)) {
        notes.push({
            name: name,
            label: moduleLabel(name),
            comment: comments[name]
        });
    }
    return notes;
});

const hasModuleComments = computed(function () {
    return moduleNotes.value.length > 0;
});

//The texts of the two statuses: the file's and the tagging's
const fileStatusText = computed(function () {
    return t('radio.library.fileStatus.' + song.value.file_status);
});

const infoStatusText = computed(function () {
    return t('radio.library.infoStatus.' + song.value.info_status);
});

//A song in the trash only has Restore and Delete permanently; the rest of the actions are for the ones outside it
const isInTrash = computed(function () {
    return song.value.deleted_at !== null && song.value.deleted_at !== undefined;
});

const canEdit = computed(function () {
    return auth.can('library.edit') && !isInTrash.value;
});

const canRestore = computed(function () {
    return auth.can('library.edit') && isInTrash.value;
});

const canDeleteForGood = computed(function () {
    return auth.can('library.edit') && isInTrash.value;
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
    return auth.can('library.edit') && !isInTrash.value && isTemporary.value;
});

const canDelete = computed(function () {
    return DELETE_STATUSES.includes(song.value.status) && auth.can('library.edit') && !isInTrash.value;
});

//Only a file that is in the catalog is cut, or has its gain set by ear
const canCut = computed(function () {
    return auth.can('library.edit') && !isInTrash.value && CATALOG_FILE_STATUSES.includes(song.value.file_status);
});

//Whoever sees the library keeps a copy of a song that has its file in the catalog
const canDownload = computed(function () {
    return !isInTrash.value && CATALOG_FILE_STATUSES.includes(song.value.file_status);
});

const downloadUrl = computed(function () {
    return songsDownloadUrl([song.value.id]);
});

//A person marks a song as ready when it is not tagged yet, e.g. one the module did not know
const canMarkTagged = computed(function () {
    return auth.can('library.edit') && !isInTrash.value && song.value.info_status !== INFO_STATUS.TAGGED;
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
            href: downloadUrl.value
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

//The comments of the modules go by hand, when a module left one wrong
const canCleanComments = computed(function () {
    return auth.can('library.edit') && !isInTrash.value && song.value.module_comments !== null;
});

//A window of a list can pick its song
const canSelect = computed(function () {
    return windowStore.listing !== null;
});

const playlistsListing = computed(function () {
    return listings.of(SONG_PLAYLISTS_KEY);
});

//The playlists the song is in, in the order of the listing
const songPlaylists = computed(function () {
    return listings.rowsOf(SONG_PLAYLISTS_KEY);
});

//Whether the song is in the selection; no song open means not picked
const isPicked = computed(function () {
    return song.value !== null && selection.has(song.value.id);
});

const hasActions = computed(function () {
    return canEdit.value || canAddToPlaylist.value || canAddToRadio.value || canKeep.value || canMarkTagged.value || canDelete.value || canDownload.value
        || canRestore.value || canDeleteForGood.value;
});

//Another song starts on the data tab
watch(function () {
    return windowStore.songId;
}, function () {
    activeTab.value = 'data';
});

//The playlists are read only while their tab is shown for an open song
watch(function () {
    return [activeTab.value, windowStore.songId];
}, function () {
    if (activeTab.value === 'playlists' && windowStore.songId !== null) {
        loadSongPlaylists();
    } else {
        listings.close(SONG_PLAYLISTS_KEY);
    }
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
    //Escape in one of the dialogs closes only that dialog
    if (isEditorOpen.value || isDeleteOpen.value || isDeleteForGoodOpen.value || isScrapeOpen.value || isRedownloadOpen.value || isFindOpen.value || isCutOpen.value || isGainOpen.value || isRadioOpen.value) {
        return;
    }
    if (event.key === 'Escape') {
        windowStore.close();
    }
}

//Reads the playlists that have the song
function loadSongPlaylists() {
    listings.open(SONG_PLAYLISTS_KEY, 'playlists', {
        filters: {
            song_id: windowStore.songId
        },
        sort: 'name'
    });
}

//Asks first; the song goes when the dialog is confirmed
function openDelete() {
    isDeleteOpen.value = true;
}

//The song goes; the window closes
async function confirmDelete() {
    isDeleting.value = true;
    try {
        await songs.remove([song.value.id]);
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isDeleting.value = false;
    }
    isDeleteOpen.value = false;
    windowStore.close();
}

//The song is downloaded again when a module can, and leaves the trash; if none can it stays there. The window closes
async function restore() {
    isRestoring.value = true;
    try {
        const answer = await restoreSongs([song.value.id]);
        if (answer.restored.length > 0) {
            //It leaves the trash list at once
            songs.forget(answer.restored[0]);
            toasts.showSuccess(t('app.songWindow.restored'));
            windowStore.close();
        } else {
            toasts.showSuccess(t('app.songWindow.notRestored'));
        }
    } catch (error) {
        toasts.showError(error);
    } finally {
        isRestoring.value = false;
    }
}

//The song is gone for good; the window closes
async function confirmDeleteForGood() {
    const id = song.value.id;
    isDeletingForGood.value = true;
    try {
        await deleteSongsForGood([id]);
        songs.forget(id);
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isDeletingForGood.value = false;
    }
    isDeleteForGoodOpen.value = false;
    windowStore.close();
}

//The comments of every module go; a failure goes to a toast
async function cleanComments() {
    isCleaning.value = true;
    try {
        await songs.save([{ id: song.value.id, module_comments: null }]);
    } catch (error) {
        toasts.showError(error);
    } finally {
        isCleaning.value = false;
    }
}

//The song has no expiry any more; a failure goes to a toast
async function keep() {
    isKeeping.value = true;
    try {
        await songs.save([{ id: song.value.id, expires_at: null }]);
    } catch (error) {
        toasts.showError(error);
    } finally {
        isKeeping.value = false;
    }
}

//The song is saved as tagged by hand; a failure goes to a toast
async function markTagged() {
    isMarking.value = true;
    try {
        await songs.save([{ id: song.value.id, info_status: INFO_STATUS.TAGGED }]);
    } catch (error) {
        toasts.showError(error);
    } finally {
        isMarking.value = false;
    }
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

function formatDuration(seconds) {
    const minutes = Math.floor(seconds / 60);
    return minutes + ':' + String(seconds % 60).padStart(2, '0');
}

//One decimal in the way of the language; sign says when the + goes in front
function formatDecibels(value, sign) {
    return value.toLocaleString(locale.value, {
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
        signDisplay: sign
    });
}

function formatSize(bytes) {
    return (bytes / 1048576).toFixed(1) + ' MB';
}

//The API sends UTC without a zone mark: without it the browser would read it as local time
function formatDate(value) {
    const zoned = /(Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z';
    return new Date(zoned).toLocaleDateString(locale.value);
}

</script>
