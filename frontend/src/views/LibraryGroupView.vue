<template>
    <section class="page library-group container-xxl">
        <IconButton class="back" icon="arrow-left" :label="t('app.library.back')" :to="{ name: 'library-' + kind }" />

        <AppLoading v-if="group === null && !isReady && !hasLoadFailed" />
        <StateMessage v-if="group === null && hasLoadFailed" can-retry @retry="loadGroup" />
        <StateMessage v-else-if="group === null && isReady" :text="t('crud.group.notFound')" />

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
                <div class="group-manage">
                    <!-- Whoever sees the library makes a radio of its own with every song of the group -->
                    <IconButton icon="tower-broadcast" :label="t('groups.makeRadio')" @click="isMakeRadioOpen = true" />
                    <template v-if="canManage">
                        <IconButton icon="pen" :label="t('groups.edit')" @click="isEditing = true" />
                        <IconButton icon="object-group" :label="t('groups.mergeWith')" @click="isMerging = true" />
                        <IconButton
                            v-if="hasGhosts"
                            icon="ghost"
                            :label="ghostsButtonText"
                            :aria-pressed="String(isShowingGhosts)"
                            @click="isShowingGhosts = !isShowingGhosts"
                        />
                    </template>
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
            <ListingScroll :listing-key="albumsKey" />
            <h2 class="heading">{{ t('app.nav.songs') }}</h2>
        </template>

        <div class="card-grid">
            <SongCard v-for="song in songRows" :key="song.id" :song="song" :listing="songsListing" />
        </div>

        <StateMessage v-if="group !== null && songsListing.total === 0" :text="t('app.library.empty')" />
        <ListingScroll :listing-key="songsKey" />
        <GroupEditor v-if="group !== null" v-model="isEditing" :kind="kind" :group="group" />
        <GroupMerger v-if="group !== null" v-model="isMerging" :kind="kind" :group="group" />
        <RadioNameDialog
            v-model="isMakeRadioOpen"
            :title="t('groups.makeRadioTitle', { name: group === null ? '' : group.name })"
            :confirm-text="t('radios.create')"
            :name="group === null ? '' : group.name"
            :is-sending="isMakingRadio"
            @confirm="makeRadio"
        />
    </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import AppLoading from '../components/AppLoading.vue';
import ExternalLinks from '../components/ExternalLinks.vue';
import GhostAlbums from '../components/GhostAlbums.vue';
import GhostSongsPanel from '../components/GhostSongsPanel.vue';
import GroupCard from '../components/GroupCard.vue';
import GroupEditor from '../components/GroupEditor.vue';
import GroupMerger from '../components/GroupMerger.vue';
import IconButton from '../components/IconButton.vue';
import ListingScroll from '../components/ListingScroll.vue';
import RadioNameDialog from '../components/RadioNameDialog.vue';
import SongCard from '../components/SongCard.vue';
import StateMessage from '../components/StateMessage.vue';
import { useListing } from '../composables/useListing.js';
import { makeRadioFromGroup } from '../api/radios.js';
import { useAuthStore } from '../stores/auth.js';
import { useArtistsStore, useEntityStore, useRadiosStore } from '../stores/library.js';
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
const router = useRouter();
const radios = useRadiosStore();
const artistsStore = useArtistsStore();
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
//The dialog that names the radio made from the group, and its request
const isMakeRadioOpen = ref(false);
const isMakingRadio = ref(false);

const canManage = computed(function () {
    return auth.canEditLibrary;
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

//The songs of the group
const { listing: songsListing, rows: songRows } = useListing(songsKey, 'songs', function () {
    const filters = {};
    filters[SONG_FILTERS[props.kind]] = [props.groupId];
    return {
        filters: filters,
        sort: props.kind === 'albums' ? 'track' : 'title'
    };
});

//The albums of an artist, the newest first; the other groups have none
const { listing: albumsListing, rows: albumRows } = useListing(albumsKey, 'albums', function () {
    return {
        filters: { artist_id: props.groupId },
        sort: 'year',
        direction: 'desc'
    };
}, function () {
    return props.kind === 'artists';
});

const artistAlbums = computed(function () {
    return props.kind === 'artists' ? albumRows.value : [];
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
    loadGroup();
}, { immediate: true });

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

//A new radio with the songs the group has now; its page opens
async function makeRadio(name) {
    isMakingRadio.value = true;
    let made = null;
    try {
        made = radios.put(await makeRadioFromGroup(props.kind, props.groupId, name));
    } catch (requestError) {
        toasts.showError(requestError);
        return;
    } finally {
        isMakingRadio.value = false;
    }
    isMakeRadioOpen.value = false;
    toasts.showSuccess(t('groups.radioMade', { name: made.name }));
    const target = {
        name: 'radio',
        params: {
            id: made.id
        }
    };
    router.push(target);
}
</script>
