<template>
    <div class="library-view container-xxl">
        <SongFilters v-if="mode === 'songs'" :query="listing.query" @change="setQuery" />
        <section ref="page" class="page">
            <div class="header">
                <h1 class="title">{{ t('app.library.title') }}</h1>
                <span v-if="listing.total !== null" class="total">{{ totalText }}</span>
                <button
                    v-if="canCreate"
                    type="button"
                    class="btn btn-primary"
                    @click="creating = true"
                >
                    {{ t('app.musicbrainzCreator.new') }}
                </button>
            </div>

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
                <template v-for="songId in listing.ids" :key="songId">
                    <SongCard v-if="songs.byId[songId] !== undefined" :song="songs.byId[songId]" :list-ids="listing.ids" />
                </template>
            </div>
            <div v-else class="card-grid">
                <template v-for="groupId in listing.ids" :key="groupId">
                    <router-link
                        v-if="groupStore.byId[groupId] !== undefined"
                        class="card-link"
                        :to="{ name: ROUTE_NAMES[mode], params: { id: groupId } }"
                    >
                        <GroupCard
                            :title="groupStore.byId[groupId].name"
                            :subtitle="subtitleOf(groupStore.byId[groupId])"
                            :image-url="groupStore.byId[groupId].image"
                            :fit="mode === 'albums' ? 'contain' : 'cover'"
                            :discs="groupStore.byId[groupId].song_count"
                            :first-shell="groupId"
                        />
                    </router-link>
                </template>
            </div>

            <p v-if="listing.total === 0" class="message">
                {{ mode === 'songs' ? t('app.library.empty') : t('app.library.groupEmpty') }}
            </p>
            <div v-if="listing.error !== null" class="message error">
                <p>{{ getApiErrorText(listing.error) }}</p>
                <button type="button" class="btn btn-primary" @click="loadMore">{{ t('app.retry') }}</button>
            </div>
            <InfiniteScroll
                :disabled="!listings.hasMore(key) || listing.error !== null"
                :loading="listing.isLoading"
                @load-more="loadMore"
            />
            <MusicBrainzCreator v-if="canCreate" v-model="creating" :kind="mode" />
        </section>
    </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import GeneralInput from '../components/form/GeneralInput.vue';
import SelectInput from '../components/form/SelectInput.vue';
import SongFilters from '../components/SongFilters.vue';
import GroupCard from '../components/GroupCard.vue';
import InfiniteScroll from '../components/InfiniteScroll.vue';
import MusicBrainzCreator from '../components/MusicBrainzCreator.vue';
import SongCard from '../components/SongCard.vue';
import { useArtistsStore, useEntityStore, useSongsStore } from '../stores/entities.js';
import { useAuthStore } from '../stores/auth.js';
import { useListingsStore } from '../stores/listings.js';
import { getApiErrorText } from '../errorTexts.js';

//One page per kind of the library: songs, artists, albums or genres; the route says which
const props = defineProps({
    mode: { type: String, required: true }
});

//The sorts of each kind, as the API names them; the first is where a kind starts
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
//Wait for the typing to stop before asking the API
const SEARCH_DELAY_MS = 300;

const { t } = useI18n();
const listings = useListingsStore();
const songs = useSongsStore();
const artists = useArtistsStore();
const auth = useAuthStore();
const page = ref(null);
//The dialog that makes a new artist or album from MusicBrainz is open
const creating = ref(false);

//Only the artists and the albums can be made from MusicBrainz, and only by who manages the library
const canCreate = computed(function () {
    return (props.mode === 'artists' || props.mode === 'albums') && auth.can('library.manage');
});

const key = computed(function () {
    return 'library:' + props.mode;
});

const listing = computed(function () {
    return listings.of(key.value);
});

const groupStore = computed(function () {
    return useEntityStore(props.mode);
});

const search = ref('');
let searchTimer = null;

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

const sort = computed({
    get: function () {
        return listing.value.query.sort ?? SORTS[props.mode][0];
    },
    set: function (value) {
        setQuery({ sort: value });
    }
});

const isAscending = computed(function () {
    return listing.value.query.direction !== 'desc';
});

const totalText = computed(function () {
    const total = listing.value.total;
    if (props.mode === 'songs') {
        return t('app.library.total', { total: total }, total);
    }
    return t('app.library.groupTotal.' + props.mode, { total: total }, total);
});

//The listing of the kind keeps its search and sort: coming back shows it as it was left
watch(function () {
    return props.mode;
}, function (mode) {
    const opened = listings.listings[key.value];
    const query = opened === undefined ? defaultQuery(mode) : opened.query;
    search.value = query.search;
    listings.open(key.value, mode, query).catch(function () {});
}, { immediate: true });

watch(search, function (value) {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
        const text = value.trim();
        if (text !== listing.value.query.search) {
            setQuery({ search: text });
        }
    }, SEARCH_DELAY_MS);
});

//A new listing starts with its filters off, as null keys
function defaultQuery(mode) {
    return {
        search: '',
        sort: SORTS[mode][0],
        direction: 'asc'
    };
}

//The albums' creation date reads differently from the songs'
function labelKeyOf(value) {
    if (props.mode === 'albums' && value === 'created_at') {
        return 'browse.albumCreatedAt';
    }
    return SORT_LABELS[value];
}

function setQuery(changes) {
    scrollToStart();
    //The error stays in the listing, where the page shows it
    listings.setQuery(key.value, changes).catch(function () {});
}

//The list starts again. On a phone the filters are over it: while they are in sight the page stays put
function scrollToStart() {
    if (page.value.getBoundingClientRect().top < 0) {
        window.scrollTo(0, 0);
    }
}

function loadMore() {
    listings.loadMore(key.value).catch(function () {});
}

function toggleDirection() {
    setQuery({ direction: isAscending.value ? 'desc' : 'asc' });
}

//An album says its artist; the rest how many songs they have
function subtitleOf(row) {
    if (props.mode === 'albums') {
        return artists.byId[row.extras.artist_id]?.name ?? '';
    }
    return t('app.library.songCount', { count: row.song_count }, row.song_count);
}
</script>
