<template>
    <section class="page playlists-view container-xxl">
        <!-- The search and the filters, in the left side of the page -->
        <Teleport defer to="#left-side">
            <ListFilters
                :config="LIST_FILTERS.playlists"
                :query="state.filters"
                :search="state.search"
                @change="viewStore.setFilters('playlists', $event)"
                @search="viewStore.setSearch('playlists', $event)"
            />
        </Teleport>
        <div class="header">
            <h1 class="title">{{ t('app.playlists.title') }}</h1>
            <div v-if="auth.can('playlists.create')" class="actions">
                <RouterLink :to="{ name: 'playlist-new' }" class="btn btn-primary">
                    <i class="fa-solid fa-plus"></i> {{ t('app.playlists.new') }}
                </RouterLink>
            </div>
        </div>

        <p v-if="listing.total === 0" class="message">
            {{ t('app.playlists.empty') }}
        </p>
        <div v-else-if="listing.total !== null" class="card-grid">
            <RouterLink
                v-for="playlist in rows"
                :key="playlist.id"
                :to="{ name: 'playlist', params: { id: playlist.id } }"
                class="card-link"
            >
                <GroupCard :title="playlist.name" :subtitle="getSubtitle(playlist)" :image-url="playlist.image">
                    <template v-if="playlist.image === null" #picture>
                        <span class="discs">
                            <span
                                v-for="shell in getShells(playlist.id)"
                                :key="shell"
                                class="pocket"
                                :class="shell"
                            >
                                <span class="ov-record"></span>
                            </span>
                        </span>
                    </template>
                </GroupCard>
            </RouterLink>
        </div>
        <InfiniteScroll
            :disabled="!listings.hasMore(key) || listing.error !== null"
            :loading="listing.isLoading"
            @load-more="listings.loadMore(key)"
        />
    </section>
</template>

<script setup>
import { computed, onBeforeUnmount, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import GroupCard from '../components/GroupCard.vue';
import InfiniteScroll from '../components/InfiniteScroll.vue';
import ListFilters from '../components/ListFilters.vue';
import { useAuthStore } from '../stores/auth.js';
import { useLibraryViewStore } from '../stores/libraryView.js';
import { useListingsStore } from '../stores/listings.js';
import { LIST_FILTERS } from '../listFilters.js';

//Discs in the picture of a playlist without a cover of its own
const DISCS = 4;

const { t } = useI18n();
const auth = useAuthStore();
const listings = useListingsStore();
const viewStore = useLibraryViewStore();

//The one list of the playlists
const key = 'playlists';

const listing = computed(function () {
    return listings.of(key);
});

const rows = computed(function () {
    return listings.rowsOf(key);
});

const state = computed(function () {
    return viewStore.states.playlists;
});

//What the backend searches and filters by
const query = computed(function () {
    return {
        search: state.value.search,
        filters: state.value.filters
    };
});

//A new search or filter asks the backend for the list again
watch(query, function () {
    listings.open(key, 'playlists', query.value);
}, { immediate: true });

onBeforeUnmount(function () {
    listings.close(key);
});

//The shell classes of its discs, from the eight of the palette: the same ones for the same playlist
function getShells(playlistId) {
    const shells = [];
    for (let index = 0; index < DISCS; index++) {
        shells.push('ov-shell-' + ((playlistId + index) % 8));
    }
    return shells;
}

function getSubtitle(playlist) {
    const count = playlist.song_count ?? 0;
    return t('app.library.total', { total: count }, count);
}
</script>
