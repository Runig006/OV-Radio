<template>
    <Teleport to="body">
        <div v-if="song !== null" class="song-window-backdrop" @click="windowStore.close"></div>
        <aside
            v-if="song !== null"
            ref="panel"
            class="song-window"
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
                    <dt>{{ t('app.songWindow.status') }}</dt>
                    <dd>{{ statusText }}</dd>
                </div>
                <div v-if="waitText !== null" class="fact wide">
                    <dt>{{ t('app.songWindow.tagHint.title') }}</dt>
                    <dd class="note">
                        {{ waitText }}
                        <router-link
                            v-if="song.tag_hint_module"
                            :to="{ name: 'logs', query: { file: song.tag_hint_module + '.log' } }"
                            @click="windowStore.close"
                        >
                            {{ t('app.songWindow.tagHint.log', { module: song.tag_hint_module }) }}
                        </router-link>
                    </dd>
                </div>
                <div v-if="song.edited_at !== null" class="fact">
                    <dt>{{ t('app.songWindow.edited') }}</dt>
                    <dd>{{ formatDate(song.edited_at) }}</dd>
                </div>
            </dl>
            <ExternalLinks class="links" :external-ids="externalIds" />
            <div v-if="hasActions" class="actions">
                <button v-if="canEdit" type="button" class="btn btn-secondary" @click="isEditorOpen = true">
                    <i class="fa-solid fa-pen" aria-hidden="true"></i> {{ t('app.songWindow.edit') }}
                </button>
                <button v-if="canDelete" type="button" class="btn btn-danger" @click="openDelete">
                    <i class="fa-solid fa-trash" aria-hidden="true"></i> {{ t('app.songWindow.delete') }}
                </button>
                <button v-if="canRetry" type="button" class="btn btn-primary" :disabled="isRetrying" @click="retry">
                    <i class="fa-solid fa-rotate" aria-hidden="true"></i> {{ t('app.retry') }}
                </button>
            </div>
            <p v-if="retryError !== null" class="retry-error">
                {{ getApiErrorText(retryError) }}
            </p>
        </aside>
        <!-- The dialogs are outside the window: its styles and its clicks do not reach them -->
        <SongEditor v-if="song !== null" v-model="isEditorOpen" :song="song" />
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
import { SONG_STATUS } from '../songStatus.js';
import ExternalLinks from './ExternalLinks.vue';
import AppDialog from './AppDialog.vue';
import SongEditor from './SongEditor.vue';
import { useAlbumsStore, useArtistsStore, useGenresStore, useSongsStore } from '../stores/entities.js';
import { useSongWindowStore } from '../stores/songWindow.js';
import { useSongSelectionStore } from '../stores/songSelection.js';
import { useAuthStore } from '../stores/auth.js';
import { INVALID_DATA_STATUS } from '../api/client.js';
import { deleteSongs, retrySongs } from '../api/songs.js';
import { getApiErrorText } from '../errorTexts.js';

//Room the window keeps from the card and from the edges of the screen
const GAP = 12;
const WIDTH = 340;
//Under this width it is a sheet at the bottom of the screen
const SHEET_BELOW = 600;
//What the status says when the card's own texts do not cover it
const STATUS_TEXTS = {
    [SONG_STATUS.READY]: 'app.songWindow.statuses.ready',
    [SONG_STATUS.PLACE_PENDING]: 'app.songWindow.statuses.placePending',
    [SONG_STATUS.TAG_PENDING]: 'app.songStatus.tagPending',
    [SONG_STATUS.DOWNLOADING]: 'app.songStatus.downloading',
    [SONG_STATUS.FAILED]: 'app.songStatus.failed',
    [SONG_STATUS.TAG_FAILED]: 'app.songStatus.tagFailed'
};
//Statuses the retry button shows on
const RETRY_STATUSES = [SONG_STATUS.FAILED, SONG_STATUS.TAG_FAILED];
//Statuses the edit button and the delete button show on
const EDIT_STATUSES = [SONG_STATUS.READY, SONG_STATUS.ALTERED];
const DELETE_STATUSES = [SONG_STATUS.READY, SONG_STATUS.ALTERED, SONG_STATUS.FAILED, SONG_STATUS.TAG_FAILED];
//The codes the API gives a song it cannot delete; each one has its text
const DELETE_ERRORS = ['in_playlist', 'busy', 'no_file'];

const { t, locale } = useI18n();
const route = useRoute();
const windowStore = useSongWindowStore();
const selection = useSongSelectionStore();
const songs = useSongsStore();
const albums = useAlbumsStore();
const artistsStore = useArtistsStore();
const genresStore = useGenresStore();
const panel = ref(null);
const panelHeight = ref(0);
const auth = useAuthStore();
const isRetrying = ref(false);
const retryError = ref(null);
const isEditorOpen = ref(false);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const deleteError = ref(null);
const isCoverLoaded = ref(false);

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

//The ids of its services, with its MusicBrainz recording as one more
const externalIds = computed(function () {
    if (song.value.musicbrainz_id === null) {
        return song.value.external_ids;
    }
    return song.value.external_ids.concat([
        {
            provider: 'musicbrainz',
            external_id: song.value.musicbrainz_id,
            url: song.value.musicbrainz_url
        }
    ]);
});

const year = computed(function () {
    return song.value.year ?? album.value?.extras.year ?? null;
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

const statusText = computed(function () {
    const key = STATUS_TEXTS[song.value.status];
    return key === undefined ? String(song.value.status) : t(key);
});

//Why a song waiting to be identified is not yet: what the module said and when it is tried again
const waitText = computed(function () {
    if (song.value.status !== SONG_STATUS.TAG_PENDING || !song.value.tag_hint) {
        return null;
    }
    if (!song.value.tag_retry_at) {
        return t('app.songWindow.tagHint.noRetry', { hint: song.value.tag_hint });
    }
    return t('app.songWindow.tagHint.retry', {
        hint: song.value.tag_hint,
        time: formatDateTime(song.value.tag_retry_at)
    });
});

const canRetry = computed(function () {
    return RETRY_STATUSES.includes(song.value.status) && auth.can('downloads.manage');
});

const canEdit = computed(function () {
    return EDIT_STATUSES.includes(song.value.status) && auth.can('library.manage');
});

const canDelete = computed(function () {
    return DELETE_STATUSES.includes(song.value.status) && auth.can('library.manage');
});

//A window of a list can pick its song
const canSelect = computed(function () {
    return windowStore.listIds !== null;
});

//Whether the song is in the selection; no song open means not picked
const isPicked = computed(function () {
    return song.value !== null && selection.has(song.value.id);
});

const hasActions = computed(function () {
    return canEdit.value || canDelete.value || canRetry.value;
});

//What the delete failed with, in words: the codes of the API have their own text
const deleteErrorText = computed(function () {
    if (deleteError.value === null) {
        return null;
    }
    const code = deleteError.value.errors['ids.0'];
    if (deleteError.value.statusCode === INVALID_DATA_STATUS && DELETE_ERRORS.includes(code)) {
        return t('app.songWindow.deleteErrors.' + code);
    }
    return getApiErrorText(deleteError.value);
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
    retryError.value = null;
    deleteError.value = null;
    requestAnimationFrame(function () {
        panelHeight.value = panel.value === null ? 0 : panel.value.offsetHeight;
    });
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
    if (isEditorOpen.value || isDeleteOpen.value) {
        return;
    }
    if (event.key === 'Escape') {
        windowStore.close();
    }
}

//Asks first; the song goes when the dialog is confirmed
function openDelete() {
    deleteError.value = null;
    isDeleteOpen.value = true;
}

//The file goes to the trash; the window closes and the song.deleted event takes the song out of the lists
async function confirmDelete() {
    isDeleting.value = true;
    deleteError.value = null;
    try {
        await deleteSongs([song.value.id]);
    } catch (error) {
        deleteError.value = error;
        return;
    } finally {
        isDeleting.value = false;
    }
    isDeleteOpen.value = false;
    windowStore.close();
}

//The new status comes as song.updated
async function retry() {
    retryError.value = null;
    isRetrying.value = true;
    try {
        await retrySongs([song.value.id]);
    } catch (error) {
        retryError.value = error;
    } finally {
        isRetrying.value = false;
    }
}

//Picks or unpicks the song, then the window closes
function toggleSelected() {
    selection.toggle(song.value.id, windowStore.listIds);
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

function formatDate(value) {
    return new Date(value).toLocaleDateString(locale.value);
}

//The API sends UTC without a zone mark: without it the browser would read it as local time
function formatDateTime(value) {
    const zoned = /(Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z';
    return new Date(zoned).toLocaleString(locale.value);
}
</script>
