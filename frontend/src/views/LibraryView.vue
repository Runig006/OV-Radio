<template>
    <div class="library-view container-xxl">
        <SongFilters v-if="mode === 'songs'" :query="state.filters" @change="setFilters" />
        <section class="page">
            <div class="header">
                <h1 class="title">{{ t('app.library.title') }}</h1>
                <span v-if="listing.total !== null" class="total">{{ totalText }}</span>
                <button
                    v-if="canCreate"
                    type="button"
                    class="btn btn-primary"
                    @click="isCreating = true"
                >
                    <i class="fa-solid fa-plus"></i> {{ t('groups.new.' + mode) }}
                </button>
                <button
                    type="button"
                    class="btn btn-secondary"
                    :class="{ loading: listing.isLoading }"
                    :disabled="listing.isLoading"
                    @click="listings.refresh(key)"
                >
                    <i class="fa-solid fa-rotate"></i> {{ t('radio.library.refresh') }}
                </button>
            </div>
            <p v-if="mode === 'songs'" class="help">{{ t('radio.library.autoRefresh') }}</p>

            <div class="filters">
                <GeneralInput
                    v-model="searchText"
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
                <SongCard v-for="song in rows" :key="song.id" :song="song" :list-ids="listing.ids" />
            </div>
            <div v-else class="card-grid">
                <router-link
                    v-for="row in rows"
                    :key="row.id"
                    class="card-link"
                    :to="{ name: ROUTE_NAMES[mode], params: { id: row.id } }"
                >
                    <GroupCard
                        :title="row.name"
                        :subtitle="subtitleOf(row)"
                        :image-url="row.image ?? null"
                        :fit="mode === 'albums' ? 'contain' : 'cover'"
                        :discs="row.song_count ?? 0"
                        :first-shell="row.id"
                    />
                </router-link>
            </div>

            <p v-if="listing.total === 0" class="message">
                {{ mode === 'songs' ? t('app.library.empty') : t('app.library.groupEmpty') }}
            </p>
            <div v-if="listing.error !== null" class="message error">
                <p>{{ getApiErrorText(listing.error) }}</p>
                <button type="button" class="btn btn-primary" @click="listings.refresh(key)">{{ t('app.retry') }}</button>
            </div>
            <InfiniteScroll
                :disabled="!listings.hasMore(key) || listing.error !== null"
                :loading="listing.isLoading"
                @load-more="listings.loadMore(key)"
            />
        </section>
        <GroupEditor v-if="isGroupMode" v-model="isCreating" :kind="mode" @saved="openGroup" />
    </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import GroupEditor from '../components/GroupEditor.vue';
import SongFilters from '../components/SongFilters.vue';
import GroupCard from '../components/GroupCard.vue';
import InfiniteScroll from '../components/InfiniteScroll.vue';
import SongCard from '../components/SongCard.vue';
import { useAuthStore } from '../stores/auth.js';
import { useArtistsStore } from '../stores/library.js';
import { useLibraryViewStore } from '../stores/libraryView.js';
import { useListingsStore } from '../stores/listings.js';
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
//The wait after the last key typed before the search is asked for
const SEARCH_DELAY_MS = 300;

const { t } = useI18n();
const router = useRouter();
const auth = useAuthStore();
const artistsStore = useArtistsStore();
const viewStore = useLibraryViewStore();
const listings = useListingsStore();

//Only artists and albums can be created by hand
const isGroupMode = computed(function () {
    return props.mode === 'artists' || props.mode === 'albums';
});

const canCreate = computed(function () {
    return isGroupMode.value && auth.can('library.manage');
});

const isCreating = ref(false);

const state = computed(function () {
    return viewStore.states[props.mode];
});

//The list of this page, and its rows
const key = computed(function () {
    return 'library:' + props.mode;
});

const listing = computed(function () {
    return listings.of(key.value);
});

const rows = computed(function () {
    return listings.rowsOf(key.value);
});

//What the backend searches, filters and sorts by
const query = computed(function () {
    const found = {
        search: state.value.search,
        sort: state.value.sort,
        direction: state.value.direction
    };
    if (props.mode === 'songs') {
        found.filters = state.value.filters;
    }
    return found;
});

//The box is typed in at once; the search goes to the page after a pause
const searchText = ref(state.value.search);
let searchTimer = null;
let openedKey = null;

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

const totalText = computed(function () {
    const total = listing.value.total;
    if (props.mode === 'songs') {
        return t('app.library.total', { total: total }, total);
    }
    return t('app.library.groupTotal.' + props.mode, { total: total }, total);
});

watch(searchText, function (value) {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
        state.value.search = value.trim();
    }, SEARCH_DELAY_MS);
});

//Another page shows its own search
watch(function () {
    return props.mode;
}, function () {
    clearTimeout(searchTimer);
    searchText.value = state.value.search;
});

//A new page, search, sort or filter asks the backend for its list again
watch([key, query], function () {
    if (openedKey !== null && openedKey !== key.value) {
        listings.close(openedKey);
    }
    openedKey = key.value;
    listings.open(key.value, props.mode, query.value);
}, { immediate: true });

onBeforeUnmount(function () {
    clearTimeout(searchTimer);
    listings.close(key.value);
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

//Goes to the new group's page so it is seen at once, also when it was already there
function openGroup(row) {
    router.push({ name: ROUTE_NAMES[props.mode], params: { id: row.id } });
}

//An album says its artist; the rest how many songs they have
function subtitleOf(row) {
    if (props.mode === 'albums') {
        if (row.artist_ids.length === 0) {
            return t('groups.variousArtists');
        }
        const names = [];
        for (const artistId of row.artist_ids) {
            const artist = artistsStore.byId[artistId];
            names.push(artist === undefined ? '' : artist.name);
        }
        return names.join(', ');
    }
    const count = row.song_count ?? 0;
    return t('app.library.songCount', { count: count }, count);
}
</script>
