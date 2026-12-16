<template>
    <section class="page library-group container-xxl">
        <router-link class="btn btn-secondary back" :to="{ name: 'library-' + kind }">
            <i class="fa-solid fa-arrow-left" aria-hidden="true"></i>
            {{ t('app.library.back') }}
        </router-link>

        <div v-if="error !== null" class="message error">
            <p>{{ getApiErrorText(error) }}</p>
        </div>
        <p v-else-if="group === null && isLoaded" class="message">{{ t('crud.group.notFound') }}</p>

        <header v-if="group !== null" class="panel">
            <span v-if="group.image && !hasPictureFailed" class="photo">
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
                <ExternalLinks class="links" :external-ids="group.external_ids" :kind="kind" />
                <div v-if="canManage" class="group-manage">
                    <button type="button" class="btn btn-secondary" @click="isEditing = true">
                        <i class="fa-solid fa-pen" aria-hidden="true"></i>
                        {{ t('groups.edit') }}
                    </button>
                </div>
            </div>
        </header>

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
                        :discs="counts.albums[album.id] ?? 0"
                        :first-shell="album.id"
                    />
                </router-link>
            </div>
            <h2 class="heading">{{ t('app.nav.songs') }}</h2>
        </template>

        <div class="card-grid">
            <SongCard v-for="song in shownSongs" :key="song.id" :song="song" :list-ids="songIds" />
        </div>

        <p v-if="isLoaded && group !== null && groupSongs.length === 0" class="message">{{ t('app.library.empty') }}</p>
        <InfiniteScroll
            :disabled="shownCount >= groupSongs.length"
            :loading="isLoading && !isLoaded"
            @load-more="shownCount += STRETCH_SIZE"
        />
        <GroupEditor v-if="group !== null" v-model="isEditing" :kind="kind" :group="group" />
    </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import ExternalLinks from '../components/ExternalLinks.vue';
import GroupCard from '../components/GroupCard.vue';
import GroupEditor from '../components/GroupEditor.vue';
import InfiniteScroll from '../components/InfiniteScroll.vue';
import SongCard from '../components/SongCard.vue';
import { useAuthStore } from '../stores/auth.js';
import { useAlbumsStore, useArtistsStore, useEntityStore, useGenresStore, useSongCounts, useSongsStore } from '../stores/library.js';
import { getApiErrorText } from '../errorTexts.js';

//One artist, album or genre of the library with its songs
const props = defineProps({
    //artists, albums or genres
    kind: { type: String, required: true },
    groupId: { type: Number, required: true }
});

//Cards drawn at first and added each time the end of the list comes near
const STRETCH_SIZE = 60;

const { t } = useI18n();
const songsStore = useSongsStore();
const albumsStore = useAlbumsStore();
const artistsStore = useArtistsStore();
const genresStore = useGenresStore();
const counts = useSongCounts();
//Its picture did not load: the panel goes without it
const hasPictureFailed = ref(false);
//The dialog that edits the group; only for who manages the library
const auth = useAuthStore();
const isEditing = ref(false);
const shownCount = ref(STRETCH_SIZE);
const canManage = computed(function () {
    return auth.can('library.manage');
});

const store = computed(function () {
    return useEntityStore(props.kind);
});

//The group and its songs come from the library read once; what the store has already is drawn at once
const group = computed(function () {
    return store.value.byId[props.groupId] ?? null;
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

//The songs of the group: an album in the order of its disc and track, the others by title
const groupSongs = computed(function () {
    const found = [];
    for (const song of songsStore.rows) {
        if (belongsToGroup(song)) {
            found.push(song);
        }
    }
    if (props.kind === 'albums') {
        found.sort(function (a, b) {
            return positionOf(a) - positionOf(b) || a.id - b.id;
        });
    } else {
        found.sort(function (a, b) {
            return a.title.localeCompare(b.title) || a.id - b.id;
        });
    }
    return found;
});

const shownSongs = computed(function () {
    return groupSongs.value.slice(0, shownCount.value);
});

const songIds = computed(function () {
    const ids = [];
    for (const song of groupSongs.value) {
        ids.push(song.id);
    }
    return ids;
});

//The albums of an artist, the newest first
const artistAlbums = computed(function () {
    if (props.kind !== 'artists') {
        return [];
    }
    const found = [];
    for (const album of albumsStore.rows) {
        if (album.artist_id === props.groupId) {
            found.push(album);
        }
    }
    found.sort(function (a, b) {
        return (b.year ?? 0) - (a.year ?? 0) || a.id - b.id;
    });
    return found;
});

const albumArtist = computed(function () {
    if (props.kind !== 'albums' || group.value === null) {
        return null;
    }
    return artistsStore.byId[group.value.artist_id] ?? null;
});

const lineText = computed(function () {
    const found = [countText(counts.value[props.kind][props.groupId] ?? 0)];
    if (props.kind === 'artists') {
        const albumCount = artistAlbums.value.length;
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
    shownCount.value = STRETCH_SIZE;
    const loads = [songsStore.ensureLoaded(), albumsStore.ensureLoaded(), artistsStore.ensureLoaded()];
    if (props.kind === 'genres') {
        loads.push(genresStore.ensureLoaded());
    }
    Promise.all(loads).catch(function () {});
}, { immediate: true });

function belongsToGroup(song) {
    if (props.kind === 'artists') {
        return song.artist_ids.includes(props.groupId);
    }
    if (props.kind === 'genres') {
        return song.genre_ids.includes(props.groupId);
    }
    for (const entry of song.album_songs ?? []) {
        if (entry.album_id === props.groupId) {
            return true;
        }
    }
    return false;
}

//Disc and track of the song on this album, as one number to sort by
function positionOf(song) {
    for (const entry of song.album_songs ?? []) {
        if (entry.album_id === props.groupId) {
            return (entry.disc ?? 1) * 10000 + (entry.track ?? 9999);
        }
    }
    return 0;
}

//The year of an album and how many of its songs are here; the artist is already on the page
function albumSubtitle(album) {
    const count = countText(counts.value.albums[album.id] ?? 0);
    if (album.year === null) {
        return count;
    }
    return album.year + ' · ' + count;
}

function countText(count) {
    return t('app.library.songCount', { count: count }, count);
}
</script>
