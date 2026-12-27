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
        <PageHeader :title="t('app.playlists.title')">
            <template v-if="auth.can('playlists.create')" #actions>
                <IconButton
                    icon="plus"
                    variant="primary"
                    :label="t('app.playlists.new')"
                    :to="{ name: 'playlist-new' }"
                />
            </template>
        </PageHeader>

        <StateMessage v-if="listing.total === 0" :text="t('app.playlists.empty')" />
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
        <ListingScroll :listing-key="key" />
    </section>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import GroupCard from '../components/GroupCard.vue';
import IconButton from '../components/IconButton.vue';
import ListFilters from '../components/ListFilters.vue';
import ListingScroll from '../components/ListingScroll.vue';
import PageHeader from '../components/PageHeader.vue';
import StateMessage from '../components/StateMessage.vue';
import { useListing } from '../composables/useListing.js';
import { useAuthStore } from '../stores/auth.js';
import { useLibraryViewStore } from '../stores/libraryView.js';
import { LIST_FILTERS } from '../listFilters.js';

//Discs in the picture of a playlist without a cover of its own
const DISCS = 4;

const { t } = useI18n();
const auth = useAuthStore();
const viewStore = useLibraryViewStore();

//The one list of the playlists
const key = 'playlists';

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
const { listing, rows } = useListing(key, 'playlists', query);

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
