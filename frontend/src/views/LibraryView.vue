<template>
    <div class="library-view container-xxl">
        <SongFilters v-if="mode === 'songs'" :query="state.filters" @change="setFilters" />
        <section ref="page" class="page">
            <div class="header">
                <h1 class="title">{{ t('app.library.title') }}</h1>
                <span v-if="isLoaded" class="total">{{ totalText }}</span>
                <button
                    type="button"
                    class="btn btn-primary"
                    :class="{ loading: isLoading }"
                    :disabled="isLoading"
                    @click="refresh"
                >
                    <i class="fa-solid fa-rotate"></i> {{ t('radio.library.refresh') }}
                </button>
            </div>
            <p v-if="mode === 'songs'" class="help">{{ t('radio.library.autoRefresh') }}</p>

            <div class="filters">
                <GeneralInput
                    v-model="search"
                    name="search"
                    label="app.library.search"
                    :style="{ classes: 'search' }"
                />
                <SelectInput v-model="sort" name="sort" label="app.library.sort" :options="sortOptions" />
                <button
                    type="button"
                    class="btn btn-secondary btn-icon"
                    :title="isAscending ? t('app.library.ascending') : t('app.library.descending')"
                    :aria-label="isAscending ? t('app.library.ascending') : t('app.library.descending')"
                    @click="toggleDirection"
                >
                    <i :class="isAscending ? 'fa-solid fa-arrow-down-short-wide' : 'fa-solid fa-arrow-down-wide-short'"></i>
                </button>
            </div>

            <div v-if="mode === 'songs'" class="card-grid">
                <SongCard v-for="song in shownRows" :key="song.id" :song="song" :list-ids="listIds" />
            </div>
            <div v-else class="card-grid">
                <router-link
                    v-for="row in shownRows"
                    :key="row.id"
                    class="card-link"
                    :to="{ name: ROUTE_NAMES[mode], params: { id: row.id } }"
                >
                    <GroupCard
                        :title="row.name"
                        :subtitle="subtitleOf(row)"
                        :image-url="row.image ?? null"
                        :fit="mode === 'albums' ? 'contain' : 'cover'"
                        :discs="counts[mode][row.id] ?? 0"
                        :first-shell="row.id"
                    />
                </router-link>
            </div>

            <p v-if="isLoaded && filteredRows.length === 0" class="message">
                {{ mode === 'songs' ? t('app.library.empty') : t('app.library.groupEmpty') }}
            </p>
            <div v-if="error !== null" class="message error">
                <p>{{ getApiErrorText(error) }}</p>
                <button type="button" class="btn btn-primary" @click="refresh">{{ t('app.retry') }}</button>
            </div>
            <InfiniteScroll
                :disabled="shownCount >= filteredRows.length"
                :loading="isLoading && !isLoaded"
                @load-more="shownCount += STRETCH_SIZE"
            />
        </section>
    </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import SongFilters from '../components/SongFilters.vue';
import GroupCard from '../components/GroupCard.vue';
import InfiniteScroll from '../components/InfiniteScroll.vue';
import SongCard from '../components/SongCard.vue';
import { IN_PROGRESS_STATUSES } from '../fileStatus.js';
import { songPasses } from '../songFilters.js';
import { useAlbumsStore, useArtistsStore, useEntityStore, useSongCounts, useSongsStore } from '../stores/library.js';
import { useLibraryViewStore } from '../stores/libraryView.js';
import { fold } from '../utils.js';
import { getApiErrorText } from '../errorTexts.js';

//One page per kind of the library: songs, artists, albums or genres; the route says which
const props = defineProps({
    mode: { type: String, required: true }
});

//The sorts of each kind; the first is where a kind starts
const SORTS = {
    songs: ['title', 'artist', 'album', 'year', 'created_at'],
    artists: ['name', 'song_count'],
    albums: ['name', 'artist', 'year', 'created_at', 'song_count'],
    genres: ['name', 'song_count']
};
//The page each group opens
const ROUTE_NAMES = {
    artists: 'library-artist',
    albums: 'library-album',
    genres: 'library-genre'
};
//The text of each sort option
const SORT_LABELS = {
    title: 'app.library.sorts.title',
    artist: 'app.library.sorts.artist',
    album: 'app.library.sorts.album',
    year: 'app.library.sorts.year',
    created_at: 'app.library.sorts.created_at',
    name: 'app.library.groupSorts.name',
    song_count: 'app.library.groupSorts.songCount'
};
//Cards drawn at first and added each time the end of the list comes near
const STRETCH_SIZE = 60;
//While a song is pending or downloading the songs are read again this often
const REFRESH_MS = 5000;

const { t } = useI18n();
const songsStore = useSongsStore();
const artistsStore = useArtistsStore();
const albumsStore = useAlbumsStore();
const viewStore = useLibraryViewStore();
const counts = useSongCounts();
const page = ref(null);
const shownCount = ref(STRETCH_SIZE);
let timer = null;

const state = computed(function () {
    return viewStore.states[props.mode];
});

const store = computed(function () {
    return useEntityStore(props.mode);
});

const isLoaded = computed(function () {
    return songsStore.isLoaded && store.value.isLoaded;
});

const isLoading = computed(function () {
    return songsStore.isLoading || store.value.isLoading;
});

const error = computed(function () {
    return songsStore.error ?? store.value.error;
});

const search = computed({
    get: function () {
        return state.value.search;
    },
    set: function (value) {
        state.value.search = value;
    }
});

const sort = computed({
    get: function () {
        return state.value.sort;
    },
    set: function (value) {
        state.value.sort = value;
    }
});

const isAscending = computed(function () {
    return state.value.direction !== 'desc';
});

const sortOptions = computed(function () {
    const options = [];
    for (const value of SORTS[props.mode]) {
        options.push({
            value: value,
            label: t(labelKeyOf(value))
        });
    }
    return options;
});

//What the search of a row looks at, folded: a song its title, artists and album; the others their name
function searchTextOf(row) {
    if (props.mode !== 'songs') {
        return fold(row.name);
    }
    const parts = [row.title];
    for (const artistId of row.artist_ids) {
        parts.push(artistsStore.byId[artistId]?.name ?? '');
    }
    parts.push(albumsStore.byId[row.album_id]?.name ?? '');
    return fold(parts.join(' '));
}

//The value a sort compares, per row
function sortValueOf(row, name) {
    switch (name) {
        case 'title':
        case 'name':
            return fold(props.mode === 'songs' ? row.title : row.name);
        case 'artist':
            return fold(artistNameOf(row));
        case 'album':
            return fold(albumsStore.byId[row.album_id]?.name ?? '');
        case 'year':
            return (props.mode === 'songs' ? albumsStore.byId[row.album_id]?.year : row.year) ?? 0;
        case 'created_at':
            return row.created_at;
        case 'song_count':
            return counts.value[props.mode][row.id] ?? 0;
        default:
            return row.id;
    }
}

//The artist a row is sorted by: the first of a song, the artist of an album
function artistNameOf(row) {
    if (props.mode === 'albums') {
        return artistsStore.byId[row.artist_id]?.name ?? '';
    }
    return artistsStore.byId[row.artist_ids[0]]?.name ?? '';
}

//The rows that pass the search and the filters, in the order chosen
const filteredRows = computed(function () {
    const text = fold(state.value.search.trim());
    const rows = [];
    for (const row of store.value.rows) {
        if (text !== '' && !searchTextOf(row).includes(text)) {
            continue;
        }
        if (props.mode === 'songs' && !songPasses(row, state.value.filters, albumsStore.byId)) {
            continue;
        }
        rows.push(row);
    }
    const factor = isAscending.value ? 1 : -1;
    const name = state.value.sort;
    rows.sort(function (a, b) {
        const first = sortValueOf(a, name);
        const second = sortValueOf(b, name);
        if (first < second) {
            return -factor;
        }
        if (first > second) {
            return factor;
        }
        return a.id - b.id;
    });
    return rows;
});

const shownRows = computed(function () {
    return filteredRows.value.slice(0, shownCount.value);
});

//The ids of the whole list in screen order: what a selection of songs belongs to
const listIds = computed(function () {
    if (props.mode !== 'songs') {
        return [];
    }
    const ids = [];
    for (const row of filteredRows.value) {
        ids.push(row.id);
    }
    return ids;
});

const totalText = computed(function () {
    const total = filteredRows.value.length;
    if (props.mode === 'songs') {
        return t('app.library.total', { total: total }, total);
    }
    return t('app.library.groupTotal.' + props.mode, { total: total }, total);
});

//A new page, search, sort or filter starts the list from its top
watch(function () {
    return [props.mode, state.value.search, state.value.sort, state.value.direction, state.value.filters];
}, function () {
    shownCount.value = STRETCH_SIZE;
});

//Everything the page needs is read once; the songs always, for the counts and the cards
watch(function () {
    return props.mode;
}, function () {
    const loads = [songsStore.ensureLoaded(), artistsStore.ensureLoaded(), albumsStore.ensureLoaded()];
    if (props.mode === 'genres') {
        loads.push(store.value.ensureLoaded());
    }
    Promise.all(loads).catch(function () {});
}, { immediate: true });

timer = setInterval(function () {
    if (props.mode !== 'songs' || !songsStore.isLoaded) {
        return;
    }
    const isBusy = songsStore.rows.some(function (song) {
        return IN_PROGRESS_STATUSES.includes(song.file_status);
    });
    if (isBusy) {
        songsStore.load(false, true).catch(function () {});
    }
}, REFRESH_MS);

onBeforeUnmount(function () {
    clearInterval(timer);
});

//The albums' creation date reads differently from the songs'
function labelKeyOf(value) {
    if (props.mode === 'albums' && value === 'created_at') {
        return 'browse.albumCreatedAt';
    }
    return SORT_LABELS[value];
}

function setFilters(changes) {
    const filters = { ...state.value.filters };
    for (const [name, value] of Object.entries(changes)) {
        if (value === null || value === undefined) {
            delete filters[name];
        } else {
            filters[name] = value;
        }
    }
    state.value.filters = filters;
}

function toggleDirection() {
    state.value.direction = isAscending.value ? 'desc' : 'asc';
}

//Reads again what changed: the rows whose last update is new, and the ones that are gone
function refresh() {
    const loads = [songsStore.load(false, false)];
    if (props.mode !== 'songs') {
        loads.push(store.value.load(false, false));
    }
    Promise.all(loads).catch(function () {});
}

//An album says its artist; the rest how many songs they have
function subtitleOf(row) {
    if (props.mode === 'albums') {
        return artistsStore.byId[row.artist_id]?.name ?? '';
    }
    const count = counts.value[props.mode][row.id] ?? 0;
    return t('app.library.songCount', { count: count }, count);
}
</script>
