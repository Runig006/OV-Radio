<template>
    <section class="page library-group container-xxl">
        <router-link class="btn btn-secondary back" :to="{ name: 'library-' + kind }">
            <i class="fa-solid fa-arrow-left" aria-hidden="true"></i>
            {{ t('app.library.back') }}
        </router-link>

        <div v-if="groupError !== null" class="message error">
            <p>{{ getApiErrorText(groupError) }}</p>
        </div>

        <header v-if="group !== null" class="panel">
            <span v-if="group.image !== null && !hasPictureFailed" class="photo">
                <img :class="{ contain: kind === 'albums' }" :src="group.image" alt="" @error="hasPictureFailed = true">
            </span>
            <div class="data">
                <h1 class="name">{{ group.name }}</h1>
                <p v-if="albumArtist !== null" class="artist">
                    <router-link :to="{ name: 'library-artist', params: { id: albumArtist.id } }">
                        {{ albumArtist.name }}
                    </router-link>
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
                </div>
            </div>
            <div v-if="description !== null" class="about">
                <p class="description">{{ description.text }}</p>
                <p class="source">
                    <a :href="description.source_url" target="_blank" rel="noopener">
                        {{ t('app.library.wikipedia') }}
                    </a>
                </p>
            </div>
        </header>

        <template v-if="kind === 'artists' && albumList.total !== null && albumList.total > 0">
            <h2 class="heading">{{ t('app.nav.albums') }}</h2>
            <div class="card-grid">
                <template v-for="albumId in albumList.ids" :key="albumId">
                    <router-link
                        v-if="albums.byId[albumId] !== undefined"
                        class="card-link"
                        :to="{ name: 'library-album', params: { id: albumId } }"
                    >
                        <GroupCard
                            :title="albums.byId[albumId].name"
                            :subtitle="albumSubtitle(albums.byId[albumId])"
                            :image-url="albums.byId[albumId].image"
                            fit="contain"
                            :discs="albums.byId[albumId].song_count"
                            :first-shell="albumId"
                        />
                    </router-link>
                </template>
            </div>
            <InfiniteScroll
                :disabled="!listings.hasMore(albumKey) || albumList.error !== null"
                :loading="albumList.isLoading"
                @load-more="loadMoreAlbums"
            />
            <h2 class="heading">{{ t('app.nav.songs') }}</h2>
        </template>
        <div v-if="albumList.error !== null" class="message error">
            <p>{{ getApiErrorText(albumList.error) }}</p>
            <button type="button" class="btn btn-primary" @click="loadMoreAlbums">{{ t('app.retry') }}</button>
        </div>

        <div class="card-grid">
            <template v-for="songId in songList.ids" :key="songId">
                <SongCard v-if="songs.byId[songId] !== undefined" :song="songs.byId[songId]" :list-ids="songList.ids" />
            </template>
        </div>

        <p v-if="songList.total === 0" class="message">{{ t('app.library.empty') }}</p>
        <div v-if="songList.error !== null" class="message error">
            <p>{{ getApiErrorText(songList.error) }}</p>
            <button type="button" class="btn btn-primary" @click="loadMore">{{ t('app.retry') }}</button>
        </div>
        <InfiniteScroll
            :disabled="!listings.hasMore(songKey) || songList.error !== null"
            :loading="songList.isLoading"
            @load-more="loadMore"
        />
        <GroupEditor v-if="group !== null" v-model="isEditing" :kind="kind" :group="group" />
        <GroupMerger v-if="group !== null" v-model="isMerging" :kind="kind" :group="group" />
    </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getDescription } from '../api/library.js';
import ExternalLinks from '../components/ExternalLinks.vue';
import GroupCard from '../components/GroupCard.vue';
import GroupEditor from '../components/GroupEditor.vue';
import GroupMerger from '../components/GroupMerger.vue';
import InfiniteScroll from '../components/InfiniteScroll.vue';
import SongCard from '../components/SongCard.vue';
import { useAuthStore } from '../stores/auth.js';
import { useAlbumsStore, useArtistsStore, useEntityStore, useSongsStore } from '../stores/entities.js';
import { useListingsStore } from '../stores/listings.js';
import { getApiErrorText } from '../errorTexts.js';

//One artist, album or genre of the library with its songs
const props = defineProps({
    //artists, albums or genres
    kind: { type: String, required: true },
    groupId: { type: Number, required: true }
});

//The song filter of each kind; an album keeps its order by disc and track
const SONG_QUERIES = {
    artists: function (id) {
        return { artist_ids: [id] };
    },
    albums: function (id) {
        return { album_ids: [id], sort: 'disc_track', direction: 'asc' };
    },
    genres: function (id) {
        return { genre_ids: [id] };
    }
};

const { t } = useI18n();
const listings = useListingsStore();
const songs = useSongsStore();
const albums = useAlbumsStore();
const artists = useArtistsStore();
const groupError = ref(null);
//Its picture did not load: the panel goes without it
const hasPictureFailed = ref(false);
//The lead of its Wikipedia article: asked once it is known to have one
const description = ref(null);
//The dialogs of the group: edit it, and merge it with another one; only for who manages the library
const auth = useAuthStore();
const isEditing = ref(false);
const isMerging = ref(false);
const canManage = computed(function () {
    return auth.can('library.manage');
});

const store = computed(function () {
    return useEntityStore(props.kind);
});

//From the store as soon as it has it: what the grid showed is drawn at once
const group = computed(function () {
    return store.value.byId[props.groupId] ?? null;
});

const songKey = computed(function () {
    return props.kind + ':' + props.groupId;
});

const songList = computed(function () {
    return listings.of(songKey.value);
});

//The albums of an artist have a list of their own; the other kinds never open it
const albumKey = computed(function () {
    return 'artist-albums:' + props.groupId;
});

const albumList = computed(function () {
    return listings.of(props.kind === 'artists' ? albumKey.value : null);
});

const albumArtist = computed(function () {
    if (props.kind !== 'albums' || group.value === null) {
        return null;
    }
    return artists.byId[group.value.extras.artist_id] ?? null;
});

const lineText = computed(function () {
    const value = group.value;
    const found = [countText(value.song_count)];
    if (props.kind === 'artists') {
        found.push(t('app.library.albumCount', { count: value.extras.album_count }, value.extras.album_count));
    }
    if (props.kind === 'albums' && value.extras.year !== null) {
        found.push(String(value.extras.year));
    }
    return found.join(' · ');
});

watch(function () {
    return [props.kind, props.groupId];
}, function () {
    groupError.value = null;
    hasPictureFailed.value = false;
    store.value.ensure([props.groupId]).catch(function (requestError) {
        groupError.value = requestError;
    });
    listings.open(songKey.value, 'songs', SONG_QUERIES[props.kind](props.groupId)).catch(function () {});
    if (props.kind === 'artists') {
        listings.open(albumKey.value, 'albums', {
            artist_id: props.groupId,
            sort: 'year',
            direction: 'desc'
        }).catch(function () {});
    }
}, { immediate: true });

const hasArticle = computed(function () {
    if (group.value === null) {
        return false;
    }
    for (const externalId of group.value.external_ids) {
        if (externalId.provider === 'wikipedia') {
            return true;
        }
    }
    return false;
});

watch(function () {
    return [props.kind, props.groupId, hasArticle.value];
}, function () {
    description.value = null;
    if (!hasArticle.value) {
        return;
    }
    const asked = [props.kind, props.groupId];
    getDescription(props.kind, props.groupId).then(function (found) {
        //An answer for a group left meanwhile is dropped
        if (asked[0] === props.kind && asked[1] === props.groupId) {
            description.value = found;
        }
    }).catch(function () {});
}, { immediate: true });

function loadMore() {
    listings.loadMore(songKey.value).catch(function () {});
}

function loadMoreAlbums() {
    listings.loadMore(albumKey.value).catch(function () {});
}

//The year of an album and how many of its songs are here; the artist is already on the page
function albumSubtitle(album) {
    const count = countText(album.song_count);
    if (album.extras.year === null) {
        return count;
    }
    return album.extras.year + ' · ' + count;
}

function countText(count) {
    return t('app.library.songCount', { count: count }, count);
}
</script>
