<template>
    <section class="page library-group container-xxl">
        <router-link class="btn btn-secondary back" :to="{ name: 'library-' + kind }">
            <i class="fa-solid fa-arrow-left" aria-hidden="true"></i>
            {{ t('app.library.back') }}
        </router-link>

        <AppLoading v-if="group === null && !isReady && !hasLoadFailed" />
        <p v-if="group === null && isReady && !hasLoadFailed" class="message">{{ t('crud.group.notFound') }}</p>

        <header v-if="group !== null" class="panel">
            <span v-if="group.image && !hasPictureFailed" class="photo">
                <img :class="{ contain: kind === 'albums' }" :src="group.image" alt="" @error="hasPictureFailed = true">
            </span>
            <div class="data">
                <h1 class="name">{{ group.name }}</h1>
                <p v-if="kind === 'albums'" class="artist">
                    <template v-if="albumArtists.length > 0">
                        <template v-for="(albumArtist, index) in albumArtists" :key="albumArtist.id">
                            <span v-if="index > 0">, </span>
                            <router-link :to="{ name: 'library-artist', params: { id: albumArtist.id } }">
                                {{ albumArtist.name }}
                            </router-link>
                        </template>
                    </template>
                    <span v-else>{{ t('groups.variousArtists') }}</span>
                </p>
                <p class="line">{{ lineText }}</p>
                <ExternalLinks class="links" :external-ids="group.external_ids" />
                <div v-if="canManage" class="group-manage">
                    <button type="button" class="btn btn-secondary" @click="isEditing = true">
                        <i class="fa-solid fa-pen" aria-hidden="true"></i>
                        {{ t('groups.edit') }}
                    </button>
                    <button type="button" class="btn btn-secondary" @click="isMerging = true">
                        <i class="fa-solid fa-object-group" aria-hidden="true"></i>
                        {{ t('groups.mergeWith') }}
                    </button>
                    <button
                        v-if="hasGhosts"
                        type="button"
                        class="btn btn-secondary"
                        :aria-pressed="isShowingGhosts"
                        @click="isShowingGhosts = !isShowingGhosts"
                    >
                        <i class="fa-solid fa-ghost" aria-hidden="true"></i>
                        {{ ghostsButtonText }}
                    </button>
                </div>
            </div>
        </header>

        <!-- What the library does not have of the group, asked to the modules only when the button says so -->
        <template v-if="group !== null && isShowingGhosts">
            <h2 class="heading">
                {{ kind === 'artists' ? t('groups.ghosts.albumsTitle') : t('groups.ghosts.songsTitle') }}
            </h2>
            <GhostAlbums v-if="kind === 'artists'" :artist-id="groupId" />
            <GhostSongsPanel v-else :album-id="groupId" />
        </template>

        <template v-if="kind === 'artists' && artistAlbums.length > 0">
            <h2 class="heading">{{ t('app.nav.albums') }}</h2>
            <div class="card-grid">
                <router-link
                    v-for="album in artistAlbums"
                    :key="album.id"
                    class="card-link"
                    :to="{ name: 'library-album', params: { id: album.id } }"
                >
                    <GroupCard
                        :title="album.name"
                        :subtitle="albumSubtitle(album)"
                        :image-url="album.image ?? null"
                        fit="contain"
                        :discs="album.song_count ?? 0"
                        :first-shell="album.id"
                    />
                </router-link>
            </div>
            <InfiniteScroll
                :disabled="!listings.hasMore(albumsKey) || albumsListing.error !== null"
                :loading="albumsListing.isLoading"
                @load-more="listings.loadMore(albumsKey)"
            />
            <h2 class="heading">{{ t('app.nav.songs') }}</h2>
        </template>

        <div class="card-grid">
            <SongCard v-for="song in songRows" :key="song.id" :song="song" :listing="songsListing" />
        </div>

        <p v-if="group !== null && songsListing.total === 0" class="message">{{ t('app.library.empty') }}</p>
        <InfiniteScroll
            :disabled="!listings.hasMore(songsKey) || songsListing.error !== null"
            :loading="songsListing.isLoading"
            @load-more="listings.loadMore(songsKey)"
        />
        <GroupEditor v-if="group !== null" v-model="isEditing" :kind="kind" :group="group" />
        <GroupMerger v-if="group !== null" v-model="isMerging" :kind="kind" :group="group" />
    </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppLoading from '../components/AppLoading.vue';
import ExternalLinks from '../components/ExternalLinks.vue';
import GhostAlbums from '../components/GhostAlbums.vue';
import GhostSongsPanel from '../components/GhostSongsPanel.vue';
import GroupCard from '../components/GroupCard.vue';
import GroupEditor from '../components/GroupEditor.vue';
import GroupMerger from '../components/GroupMerger.vue';
import InfiniteScroll from '../components/InfiniteScroll.vue';
import SongCard from '../components/SongCard.vue';
import { useAuthStore } from '../stores/auth.js';
import { useArtistsStore, useEntityStore } from '../stores/library.js';
import { useListingsStore } from '../stores/listings.js';
import { useToastStore } from '../stores/toasts.js';

//One artist, album or genre of the library with its songs
const props = defineProps({
    //artists, albums or genres
    kind: { type: String, required: true },
    groupId: { type: Number, required: true }
});

//The filter that names the group, in the songs of each kind of group
const SONG_FILTERS = {
    artists: 'artist_ids',
    genres: 'genre_ids',
    albums: 'album_ids'
};
//The backend answers 404 for a group it does not have
const NOT_FOUND_STATUS = 404;

const { t } = useI18n();
const artistsStore = useArtistsStore();
const listings = useListingsStore();
const toasts = useToastStore();
//Its picture did not load: the panel goes without it
const hasPictureFailed = ref(false);
//The dialog that edits the group; only for who manages the library
const auth = useAuthStore();
const isEditing = ref(false);
//The dialog that merges the group with another one
const isMerging = ref(false);
//The albums of an artist or the songs of an album the library does not have are shown; a genre has none
const isShowingGhosts = ref(false);
//The group asked for on open, and whether asking for it failed (the toast said what)
const isReady = ref(false);
const hasLoadFailed = ref(false);
//The lists this page holds open
let openedKeys = [];

const canManage = computed(function () {
    return auth.can('library.edit');
});

const store = computed(function () {
    return useEntityStore(props.kind);
});

const hasGhosts = computed(function () {
    return props.kind === 'artists' || props.kind === 'albums';
});

const ghostsButtonText = computed(function () {
    if (isShowingGhosts.value) {
        return t('groups.ghosts.hide');
    }
    return props.kind === 'artists' ? t('groups.ghosts.showAlbums') : t('groups.ghosts.showSongs');
});

const group = computed(function () {
    return store.value.byId[props.groupId] ?? null;
});

const songsKey = computed(function () {
    return 'group:' + props.kind + ':' + props.groupId;
});

const albumsKey = computed(function () {
    return 'albums-of:' + props.groupId;
});

const songsListing = computed(function () {
    return listings.of(songsKey.value);
});

const albumsListing = computed(function () {
    return listings.of(albumsKey.value);
});

const songRows = computed(function () {
    return listings.rowsOf(songsKey.value);
});

//The albums of an artist, the newest first
const artistAlbums = computed(function () {
    if (props.kind !== 'artists') {
        return [];
    }
    return listings.rowsOf(albumsKey.value);
});

//The artists of an album in their order; none is various artists
const albumArtists = computed(function () {
    const rows = [];
    if (props.kind !== 'albums' || group.value === null) {
        return rows;
    }
    for (const artistId of group.value.artist_ids) {
        const row = artistsStore.byId[artistId];
        rows.push(row === undefined ? { id: artistId, name: '' } : row);
    }
    return rows;
});

const lineText = computed(function () {
    const found = [countText(songsListing.value.total ?? 0)];
    if (props.kind === 'artists') {
        const albumCount = albumsListing.value.total ?? 0;
        found.push(t('app.library.albumCount', { count: albumCount }, albumCount));
    }
    if (props.kind === 'albums' && group.value.year !== null) {
        found.push(String(group.value.year));
    }
    return found.join(' · ');
});

watch(function () {
    return [props.kind, props.groupId];
}, function () {
    hasPictureFailed.value = false;
    isShowingGhosts.value = false;
    openListings();
    loadGroup();
}, { immediate: true });

onBeforeUnmount(closeListings);

//The lists of the old group are closed, and the ones of this group opened: its songs, and the albums of an artist
function openListings() {
    closeListings();
    const filters = {};
    filters[SONG_FILTERS[props.kind]] = [props.groupId];
    const songsQuery = {
        filters: filters,
        sort: props.kind === 'albums' ? 'track' : 'title'
    };
    listings.open(songsKey.value, 'songs', songsQuery);
    openedKeys.push(songsKey.value);
    if (props.kind === 'artists') {
        const albumsQuery = {
            filters: { artist_id: props.groupId },
            sort: 'year',
            direction: 'desc'
        };
        listings.open(albumsKey.value, 'albums', albumsQuery);
        openedKeys.push(albumsKey.value);
    }
}

function closeListings() {
    for (const openedKey of openedKeys) {
        listings.close(openedKey);
    }
    openedKeys = [];
}

//The group is always asked for, its row may be old; a 404 shows the not found text
async function loadGroup() {
    isReady.value = false;
    hasLoadFailed.value = false;
    try {
        await store.value.fetch([props.groupId]);
    } catch (requestError) {
        if (requestError.statusCode !== NOT_FOUND_STATUS) {
            hasLoadFailed.value = true;
            toasts.showError(requestError);
        }
    } finally {
        isReady.value = true;
    }
}

//The year of an album and how many of its songs there are; the artist is already on the page
function albumSubtitle(album) {
    const count = countText(album.song_count ?? 0);
    if (album.year === null) {
        return count;
    }
    return album.year + ' · ' + count;
}

function countText(count) {
    return t('app.library.songCount', { count: count }, count);
}
</script>
