<template>
    <div class="library-view container-xxl">
        <!-- The search and the filters, in the left side of the page; each kind starts its own -->
        <Teleport defer to="#left-side">
            <ListFilters
                :key="mode"
                :config="LIST_FILTERS[mode]"
                :query="state.filters"
                :search="state.search"
                @change="viewStore.setFilters(mode, $event)"
                @search="viewStore.setSearch(mode, $event)"
            />
        </Teleport>
        <section class="page">
            <PageHeader :title="t('app.library.title')" :total="listing.total === null ? null : totalText">
                <template #actions>
                    <IconButton
                        v-if="canCreate"
                        icon="plus"
                        variant="primary"
                        :label="t('groups.new.' + mode)"
                        @click="isCreating = true"
                    />
                    <IconButton
                        icon="rotate"
                        :label="t('radio.library.refresh')"
                        :is-busy="listing.isLoading"
                        @click="refresh"
                    />
                </template>
            </PageHeader>
            <SortTiles v-model:field="sort" v-model:direction="direction" :fields="sortFields" />
            <p v-if="mode === 'songs'" class="help">{{ t('radio.library.autoRefresh') }}</p>

            <div v-if="mode === 'songs'" class="card-grid">
                <SongCard v-for="song in rows" :key="song.id" :song="song" :listing="listing" />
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

            <StateMessage
                v-if="listing.total === 0"
                :text="mode === 'songs' ? t('app.library.empty') : t('app.library.groupEmpty')"
            />
            <ListingScroll :listing-key="key" />
        </section>
        <GroupEditor v-if="isGroupMode" v-model="isCreating" :kind="mode" @saved="openGroup" />
    </div>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import GroupEditor from '../components/GroupEditor.vue';
import ListFilters from '../components/ListFilters.vue';
import GroupCard from '../components/GroupCard.vue';
import IconButton from '../components/IconButton.vue';
import ListingScroll from '../components/ListingScroll.vue';
import PageHeader from '../components/PageHeader.vue';
import SongCard from '../components/SongCard.vue';
import SortTiles from '../components/SortTiles.vue';
import StateMessage from '../components/StateMessage.vue';
import { useListing } from '../composables/useListing.js';
import { useAuthStore } from '../stores/auth.js';
import { useLibraryViewStore } from '../stores/libraryView.js';
import { LIST_FILTERS } from '../listFilters.js';
import { artistNamesOf } from '../rowTexts.js';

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
//The icon of each sort field
const SORT_ICONS = {
    title: 'music',
    artist: 'user',
    album: 'compact-disc',
    year: 'calendar',
    created_at: 'clock',
    name: 'font',
    song_count: 'hashtag'
};
//The text of each sort field
const SORT_LABELS = {
    title: 'app.library.sorts.title',
    artist: 'app.library.sorts.artist',
    album: 'app.library.sorts.album',
    year: 'app.library.sorts.year',
    created_at: 'app.library.sorts.created_at',
    name: 'app.library.groupSorts.name',
    song_count: 'app.library.groupSorts.songCount'
};
const { t } = useI18n();
const router = useRouter();
const auth = useAuthStore();
const viewStore = useLibraryViewStore();

//Only artists and albums can be created by hand
const isGroupMode = computed(function () {
    return props.mode === 'artists' || props.mode === 'albums';
});

const canCreate = computed(function () {
    return isGroupMode.value && auth.canEditLibrary;
});

const isCreating = ref(false);

const state = computed(function () {
    return viewStore.states[props.mode];
});

//The list of this page, and its rows
const key = computed(function () {
    return 'library:' + props.mode;
});

//What the backend searches, filters and sorts by
const query = computed(function () {
    return {
        search: state.value.search,
        filters: state.value.filters,
        sort: state.value.sort,
        direction: state.value.direction
    };
});

//A new page, search, sort or filter asks the backend for its list again
const { listing, rows, refresh } = useListing(key, function () {
    return props.mode;
}, query);

const sort = computed({
    get: function () {
        return state.value.sort;
    },
    set: function (value) {
        state.value.sort = value;
    }
});

const direction = computed({
    get: function () {
        return state.value.direction;
    },
    set: function (value) {
        state.value.direction = value;
    }
});

const sortFields = computed(function () {
    const fields = [];
    for (const value of SORTS[props.mode]) {
        fields.push({
            value: value,
            icon: SORT_ICONS[value],
            label: t(labelKeyOf(value))
        });
    }
    return fields;
});

const totalText = computed(function () {
    const total = listing.value.total;
    if (props.mode === 'songs') {
        return t('app.library.total', { total: total }, total);
    }
    return t('app.library.groupTotal.' + props.mode, { total: total }, total);
});

//The albums' creation date reads differently from the songs'
function labelKeyOf(value) {
    if (props.mode === 'albums' && value === 'created_at') {
        return 'browse.albumCreatedAt';
    }
    return SORT_LABELS[value];
}

//Goes to the new group's page so it is seen at once, also when it was already there
function openGroup(row) {
    router.push({ name: ROUTE_NAMES[props.mode], params: { id: row.id } });
}

//An album says its artist; the rest how many songs they have
function subtitleOf(row) {
    if (props.mode === 'albums') {
        return artistNamesOf(row.artist_ids, t);
    }
    const count = row.song_count ?? 0;
    return t('app.library.songCount', { count: count }, count);
}
</script>
