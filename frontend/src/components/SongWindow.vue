<template>
    <Teleport to="body">
        <div v-if="song !== null" class="song-window-backdrop" @click="windowStore.close"></div>
        <aside
            v-if="song !== null"
            ref="panel"
            class="song-window"
            :class="'on-' + activeTab"
            :style="position"
            role="dialog"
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
                    <div class="fact">
                        <dt>{{ t('app.songWindow.added') }}</dt>
                        <dd>{{ formatDate(song.created_at) }}</dd>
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
                    <div v-for="(comment, moduleName) in song.module_comments" :key="moduleName" class="fact wide">
                        <dt>{{ moduleName }}</dt>
                        <dd>{{ comment }}</dd>
                    </div>
                </dl>
                <ExternalLinks class="links" :external-ids="song.external_ids" />
            </div>

            <div v-if="activeTab === 'playlists'" class="tab-playlists">
                <p v-if="playlistsListing.error !== null" class="problem">{{ getApiErrorText(playlistsListing.error) }}</p>
                <p v-else-if="playlistsListing.total === null" class="message">{{ t('app.songWindow.playlistsLoading') }}</p>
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

            <div v-if="hasActions" class="actions">
                <p v-if="markErrorText !== null" class="retry-error">{{ markErrorText }}</p>
                <button
                    v-if="canMarkTagged"
                    type="button"
                    class="btn btn-secondary wide"
                    :class="{ loading: isMarking }"
                    :disabled="isMarking"
                    @click="markTagged"
                >
                    <i class="fa-solid fa-check" aria-hidden="true"></i> {{ t('app.songWindow.markTagged') }}
                </button>
                <button v-if="canEdit" type="button" class="btn btn-secondary" @click="isEditorOpen = true">
                    <i class="fa-solid fa-pen" aria-hidden="true"></i> {{ t('app.songWindow.edit') }}
                </button>
                <button v-if="canEdit" type="button" class="btn btn-secondary" @click="openRedownload">
                    <i class="fa-solid fa-cloud-arrow-down" aria-hidden="true"></i> {{ t('app.songWindow.redownload') }}
                </button>
                <button v-if="canDelete" type="button" class="btn btn-danger" @click="openDelete">
                    <i class="fa-solid fa-trash" aria-hidden="true"></i> {{ t('app.songWindow.delete') }}
                </button>
            </div>
        </aside>
        <!-- The dialogs are outside the window: its styles and its clicks do not reach them -->
        <SongEditor v-if="song !== null" v-model="isEditorOpen" :song="song" />
        <AppDialog
            v-if="song !== null"
            v-model="isRedownloadOpen"
            :title="t('app.songWindow.redownloadTitle', { title: song.title })"
        >
            <p>{{ t('app.songWindow.redownloadText') }}</p>
            <p v-if="redownloadErrorText !== null" class="delete-error">{{ redownloadErrorText }}</p>
            <p v-else-if="songDownloads === null">{{ t('app.songWindow.downloadsLoading') }}</p>
            <p v-else-if="songDownloads.length === 0">{{ t('app.songWindow.noDownloads') }}</p>
            <div v-else class="redownload-options" role="radiogroup">
                <label v-for="download in songDownloads" :key="download.module" class="redownload-option">
                    <input v-model="pickedModule" type="radio" name="redownload-module" :value="download.module" />
                    {{ t('app.songWindow.redownloadFrom', { module: download.module, provider: download.provider }) }}
                </label>
            </div>
            <p v-if="isRedownloadWaiting">{{ t('app.songWindow.redownloadWaiting') }}</p>
            <template #actions>
                <button type="button" class="btn btn-secondary" @click="isRedownloadOpen = false">
                    {{ t('app.songWindow.cancel') }}
                </button>
                <button
                    type="button"
                    class="btn btn-primary"
                    :class="{ loading: isQueueing }"
                    :disabled="isQueueing || pickedModule === null"
                    @click="confirmRedownload"
                >
                    <i class="fa-solid fa-cloud-arrow-down" aria-hidden="true"></i> {{ t('app.songWindow.confirmRedownload') }}
                </button>
            </template>
        </AppDialog>
        <AppDialog
            v-if="song !== null"
            v-model="isDeleteOpen"
            :title="t('app.songWindow.deleteTitle', { title: song.title })"
        >
            <p>{{ t('app.songWindow.deleteText') }}</p>
            <p v-if="deleteErrorText !== null" class="delete-error">{{ deleteErrorText }}</p>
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
    </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute } from 'vue-router';
import { INFO_STATUS } from '../infoStatus.js';
import { SONG_STATUS } from '../songStatus.js';
import ExternalLinks from './ExternalLinks.vue';
import AppDialog from './AppDialog.vue';
import SongEditor from './SongEditor.vue';
import InfiniteScroll from './InfiniteScroll.vue';
import { useAlbumsStore, useArtistsStore, useGenresStore, useSongsStore } from '../stores/library.js';
import { useListingsStore } from '../stores/listings.js';
import { useSongWindowStore } from '../stores/songWindow.js';
import { useSongSelectionStore } from '../stores/songSelection.js';
import { useAuthStore } from '../stores/auth.js';
import { getApiErrorText } from '../errorTexts.js';
import { listSongDownloads, redownloadSong } from '../api/songs.js';

//Room the window keeps from the card and from the edges of the screen
const GAP = 12;
const WIDTH = 340;
//Under this width it is a sheet at the bottom of the screen
const SHEET_BELOW = 600;
//Statuses the delete button shows on
const DELETE_STATUSES = [
    SONG_STATUS.READY,
    SONG_STATUS.ALTERED,
    SONG_STATUS.FAILED,
    SONG_STATUS.TAG_FAILED,
    SONG_STATUS.TAG_UNSURE,
    SONG_STATUS.MISSING
];
//The listing of the playlists the song is in
const SONG_PLAYLISTS_KEY = 'song-playlists';

const { t, locale } = useI18n();
const route = useRoute();
const windowStore = useSongWindowStore();
const selection = useSongSelectionStore();
const songs = useSongsStore();
const albums = useAlbumsStore();
const artistsStore = useArtistsStore();
const genresStore = useGenresStore();
const listings = useListingsStore();
//The tab shown; a new song starts on the data
const activeTab = ref('data');
const panel = ref(null);
const panelHeight = ref(0);
const auth = useAuthStore();
const isEditorOpen = ref(false);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const deleteError = ref(null);
const isMarking = ref(false);
const markError = ref(null);
const isCoverLoaded = ref(false);
//The downloads of the song, null while they are read; the module picked among them
const isRedownloadOpen = ref(false);
const songDownloads = ref(null);
const pickedModule = ref(null);
const isQueueing = ref(false);
const isRedownloadWaiting = ref(false);
const redownloadError = ref(null);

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
    return song.value.cover ?? album.value?.image ?? null;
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

//The texts of the two statuses: the file's and the tagging's
const fileStatusText = computed(function () {
    return t('radio.library.fileStatus.' + song.value.file_status);
});

const infoStatusText = computed(function () {
    return t('radio.library.infoStatus.' + song.value.info_status);
});

const canEdit = computed(function () {
    return auth.can('library.manage');
});

const canDelete = computed(function () {
    return DELETE_STATUSES.includes(song.value.status) && auth.can('library.manage');
});

//A person marks a song as ready when it is not tagged yet, e.g. one the module did not know
const canMarkTagged = computed(function () {
    return auth.can('library.manage') && song.value.info_status !== INFO_STATUS.TAGGED;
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
    return canEdit.value || canMarkTagged.value || canDelete.value;
});

//What the delete failed with: the detail of the backend, as it comes
const deleteErrorText = computed(function () {
    if (deleteError.value === null) {
        return null;
    }
    return getApiErrorText(deleteError.value);
});

//What reading the downloads or queueing one failed with, in its dialog
const redownloadErrorText = computed(function () {
    if (redownloadError.value === null) {
        return null;
    }
    return getApiErrorText(redownloadError.value);
});

//What marking the song as ready failed with, in the window
const markErrorText = computed(function () {
    if (markError.value === null) {
        return null;
    }
    return getApiErrorText(markError.value);
});

//Beside the card, on the side with room, inside the screen; a sheet on a narrow one
const position = computed(function () {
    const anchor = windowStore.anchor;
    if (anchor === null || window.innerWidth < SHEET_BELOW) {
        return {};
    }
    let left = anchor.right + GAP;
    if (left + WIDTH > window.innerWidth - GAP) {
        left = anchor.left - GAP - WIDTH;
    }
    left = Math.max(GAP, Math.min(left, window.innerWidth - GAP - WIDTH));
    const top = Math.max(GAP, Math.min(anchor.top, window.innerHeight - GAP - panelHeight.value));
    return { left: left + 'px', top: top + 'px', width: WIDTH + 'px' };
});

//Its height is known once it is drawn: then it moves up if it would leave the screen
watch(song, function () {
    deleteError.value = null;
    markError.value = null;
    measurePanel();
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
    measurePanel();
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
    if (isEditorOpen.value || isDeleteOpen.value || isRedownloadOpen.value) {
        return;
    }
    if (event.key === 'Escape') {
        windowStore.close();
    }
}

//The window is measured once it is drawn again
function measurePanel() {
    requestAnimationFrame(function () {
        panelHeight.value = panel.value === null ? 0 : panel.value.offsetHeight;
    });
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
    deleteError.value = null;
    isDeleteOpen.value = true;
}

//The song goes; the window closes
async function confirmDelete() {
    isDeleting.value = true;
    deleteError.value = null;
    try {
        await songs.remove([song.value.id]);
    } catch (error) {
        deleteError.value = error;
        return;
    } finally {
        isDeleting.value = false;
    }
    isDeleteOpen.value = false;
    windowStore.close();
}

//Opens the dialog and reads the modules that can download the song again; the only one is picked already
async function openRedownload() {
    songDownloads.value = null;
    pickedModule.value = null;
    isRedownloadWaiting.value = false;
    redownloadError.value = null;
    isRedownloadOpen.value = true;
    try {
        songDownloads.value = await listSongDownloads(song.value.id);
    } catch (error) {
        redownloadError.value = error;
        return;
    }
    if (songDownloads.value.length === 1) {
        pickedModule.value = songDownloads.value[0].module;
    }
}

//Queues the download with the picked module; the dialog closes, or says the same one is already waiting
async function confirmRedownload() {
    isQueueing.value = true;
    redownloadError.value = null;
    let answer;
    try {
        answer = await redownloadSong(song.value.id, pickedModule.value);
    } catch (error) {
        redownloadError.value = error;
        return;
    } finally {
        isQueueing.value = false;
    }
    if (answer.queued) {
        isRedownloadOpen.value = false;
    } else {
        isRedownloadWaiting.value = true;
    }
}

//The song is saved as tagged by hand; a failure stays in the window
async function markTagged() {
    isMarking.value = true;
    markError.value = null;
    try {
        await songs.save([{ id: song.value.id, info_status: INFO_STATUS.TAGGED }]);
    } catch (error) {
        markError.value = error;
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

function formatSize(bytes) {
    return (bytes / 1048576).toFixed(1) + ' MB';
}

//The API sends UTC without a zone mark: without it the browser would read it as local time
function formatDate(value) {
    const zoned = /(Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z';
    return new Date(zoned).toLocaleDateString(locale.value);
}

</script>
