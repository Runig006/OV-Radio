<template>
    <section class="duplicates-view">
        <AppSheet :title="t('groups.duplicates.title')" icon="list" :note="noteText" :intro="t('groups.duplicates.intro')">
            <template #head>
                <div class="kinds" role="group" :aria-label="t('groups.duplicates.kindsAria')">
                    <button
                        v-for="name in KINDS"
                        :key="name"
                        type="button"
                        class="btn"
                        :class="name === kind ? 'btn-primary' : 'btn-secondary'"
                        :aria-pressed="String(name === kind)"
                        @click="pickKind(name)"
                    >
                        {{ t('groups.duplicates.kinds.' + name) }}
                    </button>
                </div>
            </template>
            <div class="body">
                <p v-if="hasLoadFailed" class="message">
                    <button type="button" class="btn btn-primary" @click="load">{{ t('app.retry') }}</button>
                </p>
                <p v-else-if="pairs === null" class="empty">{{ t('groups.duplicates.loading') }}</p>
                <p v-else-if="pairs.length === 0" class="empty">{{ t('groups.duplicates.none') }}</p>
                <ul v-else class="pairs">
                    <li v-for="pair in pairs" :key="pairKey(pair)" class="pair">
                        <div v-for="row in [pair.first, pair.second]" :key="row.id" class="row">
                            <div class="info">
                                <span class="picture">
                                    <img v-if="pictureOf(row)" :src="pictureOf(row)" alt="">
                                    <i v-else :class="'fa-solid ' + ICONS[kind]" aria-hidden="true"></i>
                                </span>
                                <div class="text">
                                    <button v-if="kind === 'songs'" type="button" class="name link" @click="openSong(row)">
                                        {{ nameOf(row) }}
                                    </button>
                                    <RouterLink v-else class="name" :to="{ name: ROUTE_NAMES[kind], params: { id: row.id } }">
                                        {{ nameOf(row) }}
                                    </RouterLink>
                                    <span class="subtitle">{{ subtitleOf(row) }}</span>
                                    <span v-if="row.aliases.length > 0" class="aliases">
                                        {{ t('groups.duplicates.aliases', { aliases: row.aliases.join(', ') }) }}
                                    </span>
                                </div>
                            </div>
                            <button
                                v-if="canManage"
                                type="button"
                                class="btn btn-secondary keep"
                                :disabled="busyKey !== null"
                                :class="{ loading: busyKey === pairKey(pair) + '-' + row.id }"
                                @click="merge(pair, row)"
                            >
                                <i class="fa-solid fa-object-group" aria-hidden="true"></i> {{ t('groups.duplicates.keep') }}
                            </button>
                        </div>
                        <button
                            v-if="canManage"
                            type="button"
                            class="btn btn-secondary apart"
                            :disabled="busyKey !== null"
                            :class="{ loading: busyKey === pairKey(pair) }"
                            @click="markApart(pair)"
                        >
                            <i class="fa-solid fa-not-equal" aria-hidden="true"></i> {{ t('groups.duplicates.notSame') }}
                        </button>
                    </li>
                </ul>
                <div v-if="total > PAGE_SIZE" class="pager">
                    <button type="button" class="btn btn-secondary" :disabled="offset === 0 || isLoading" @click="goTo(offset - PAGE_SIZE)">
                        <i class="fa-solid fa-chevron-left" aria-hidden="true"></i> {{ t('groups.duplicates.previous') }}
                    </button>
                    <span class="range">{{ rangeText }}</span>
                    <button
                        type="button"
                        class="btn btn-secondary"
                        :disabled="offset + PAGE_SIZE >= total || isLoading"
                        @click="goTo(offset + PAGE_SIZE)"
                    >
                        {{ t('groups.duplicates.next') }} <i class="fa-solid fa-chevron-right" aria-hidden="true"></i>
                    </button>
                </div>
            </div>
        </AppSheet>
        <AppDialog v-model="isMergeOpen" :title="t('groups.duplicates.mergeTitle')">
            <template v-if="mergeAsk">
                <div v-for="side in mergeSides" :key="side.role" class="side" :class="side.role">
                    <span class="tag">
                        <i :class="'fa-solid ' + (side.role === 'kept' ? 'fa-check' : 'fa-trash-can')" aria-hidden="true"></i>
                        {{ t('groups.duplicates.' + side.role) }}
                    </span>
                    <div class="info">
                        <span class="picture">
                            <img v-if="pictureOf(side.row)" :src="pictureOf(side.row)" alt="">
                            <i v-else :class="'fa-solid ' + ICONS[kind]" aria-hidden="true"></i>
                        </span>
                        <div class="text">
                            <span class="name">{{ nameOf(side.row) }}</span>
                            <span class="subtitle">{{ subtitleOf(side.row) }}</span>
                            <span v-if="side.row.aliases.length > 0" class="aliases">
                                {{ t('groups.duplicates.aliases', { aliases: side.row.aliases.join(', ') }) }}
                            </span>
                        </div>
                    </div>
                </div>
                <p class="moves">{{ t('groups.duplicates.moves.' + kind) }}</p>
            </template>
            <template #actions>
                <button type="button" class="btn btn-secondary" @click="isMergeOpen = false">
                    {{ t('groups.duplicates.cancel') }}
                </button>
                <button type="button" class="btn btn-primary" :disabled="busyKey !== null" @click="confirmMerge">
                    {{ t('groups.duplicates.merge') }}
                </button>
            </template>
        </AppDialog>
    </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import AppDialog from '../components/AppDialog.vue';
import AppSheet from '../components/AppSheet.vue';
import { listDuplicates, saveRows } from '../api/crud.js';
import { useAuthStore } from '../stores/auth.js';
import { getSongCover, useAlbumsStore, useArtistsStore, useEntityStore } from '../stores/library.js';
import { useSongWindowStore } from '../stores/songWindow.js';
import { useToastStore } from '../stores/toasts.js';

//The pairs of rows that look like the same one, kind by kind and a page at a time from QUERY /<kind>/duplicates: one
//of the two is kept and the other merged into it, or they are marked apart and never shown again
const KINDS = ['artists', 'albums', 'songs', 'genres'];
const PAGE_SIZE = 20;
const ROUTE_NAMES = {
    artists: 'library-artist',
    albums: 'library-album',
    genres: 'library-genre'
};
//What a row without a picture shows
const ICONS = {
    artists: 'fa-user',
    albums: 'fa-compact-disc',
    songs: 'fa-music',
    genres: 'fa-tag'
};

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const toasts = useToastStore();
const artistsStore = useArtistsStore();
const albumsStore = useAlbumsStore();
const songWindow = useSongWindowStore();
//null until the page is read
const pairs = ref(null);
const total = ref(0);
const offset = ref(0);
const isLoading = ref(false);
const hasLoadFailed = ref(false);
//The pair, or the pair and the row it keeps, whose request runs; one at a time
const busyKey = ref(null);
//The merge being asked: {pair, kept, gone}; the dialog stays open until it is done or cancelled
const isMergeOpen = ref(false);
const mergeAsk = ref(null);
//Each read has a number: the answer of an older one is dropped
let loadNumber = 0;

//The kind is in the query, so a reload keeps it
const kind = computed(function () {
    return KINDS.includes(route.query.kind) ? route.query.kind : KINDS[0];
});

//The two rows of the merge being asked, the one that stays first
const mergeSides = computed(function () {
    if (mergeAsk.value === null) {
        return [];
    }
    return [
        { role: 'kept', row: mergeAsk.value.kept },
        { role: 'gone', row: mergeAsk.value.gone }
    ];
});

const canManage = computed(function () {
    return auth.can('library.edit');
});

const noteText = computed(function () {
    if (pairs.value === null) {
        return null;
    }
    return t('groups.duplicates.count', { count: total.value }, total.value);
});

const rangeText = computed(function () {
    return t('groups.duplicates.range', {
        from: offset.value + 1,
        to: Math.min(offset.value + PAGE_SIZE, total.value),
        total: total.value
    });
});

watch(kind, function () {
    offset.value = 0;
    pairs.value = null;
    load();
});

onMounted(load);

//The page at offset; a page left empty by the last action goes one back
async function load() {
    loadNumber += 1;
    const asked = loadNumber;
    const askedKind = kind.value;
    isLoading.value = true;
    try {
        let result = await listDuplicates(askedKind, { offset: offset.value, limit: PAGE_SIZE });
        if (result.items.length === 0 && offset.value > 0 && result.total > 0) {
            offset.value = Math.max(0, Math.floor((result.total - 1) / PAGE_SIZE) * PAGE_SIZE);
            result = await listDuplicates(askedKind, { offset: offset.value, limit: PAGE_SIZE });
        }
        if (asked !== loadNumber) {
            return;
        }
        const store = useEntityStore(askedKind);
        const page = [];
        for (const item of result.items) {
            page.push({ first: store.put(item.first), second: store.put(item.second) });
        }
        pairs.value = page;
        total.value = result.total;
        hasLoadFailed.value = false;
        await fetchMissingNames(askedKind, page);
    } catch (error) {
        if (asked === loadNumber) {
            hasLoadFailed.value = true;
            toasts.showError(error);
        }
    } finally {
        if (asked === loadNumber) {
            isLoading.value = false;
        }
    }
}

//The artists of the albums and the albums of the songs the stores lack, so their lines can name them
async function fetchMissingNames(askedKind, page) {
    const artistIds = new Set();
    const albumIds = new Set();
    for (const pair of page) {
        for (const row of [pair.first, pair.second]) {
            if (askedKind === 'albums' || askedKind === 'songs') {
                for (const artistId of row.artist_ids) {
                    if (artistsStore.byId[artistId] === undefined) {
                        artistIds.add(artistId);
                    }
                }
            }
            if (askedKind === 'songs' && row.album_id !== null && albumsStore.byId[row.album_id] === undefined) {
                albumIds.add(row.album_id);
            }
        }
    }
    if (artistIds.size > 0) {
        await artistsStore.fetch([...artistIds]);
    }
    if (albumIds.size > 0) {
        await albumsStore.fetch([...albumIds]);
    }
}

function pickKind(name) {
    router.replace({ query: { ...route.query, kind: name } });
}

function goTo(newOffset) {
    offset.value = Math.max(0, newOffset);
    load();
}

function pairKey(pair) {
    return pair.first.id + '-' + pair.second.id;
}

function nameOf(row) {
    return kind.value === 'songs' ? row.title : row.name;
}

function pictureOf(row) {
    if (kind.value === 'songs') {
        return getSongCover(row);
    }
    return row.image ?? null;
}

//The line under a row: its artists, its album or its year, and its songs, so two rows of one name can be told apart
function subtitleOf(row) {
    const parts = [];
    if (kind.value === 'albums' || kind.value === 'songs') {
        const names = [];
        for (const artistId of row.artist_ids) {
            const artistRow = artistsStore.byId[artistId];
            if (artistRow !== undefined) {
                names.push(artistRow.name);
            }
        }
        parts.push(names.length > 0 ? names.join(', ') : t('groups.variousArtists'));
    }
    if (kind.value === 'songs' && row.album_id !== null) {
        const albumRow = albumsStore.byId[row.album_id];
        if (albumRow !== undefined) {
            parts.push(albumRow.name);
        }
    }
    if (kind.value === 'albums' && row.year !== null) {
        parts.push(String(row.year));
    }
    if (kind.value !== 'songs') {
        const count = row.song_count ?? 0;
        parts.push(t('groups.songs', { count: count }, count));
    }
    return parts.join(' · ');
}

function openSong(row) {
    songWindow.open(row.id, null);
}

//The other row of the pair goes into the one picked, after asking in the dialog
function merge(pair, kept) {
    const gone = kept.id === pair.first.id ? pair.second : pair.first;
    mergeAsk.value = { pair: pair, kept: kept, gone: gone };
    isMergeOpen.value = true;
}

async function confirmMerge() {
    const { pair, kept, gone } = mergeAsk.value;
    busyKey.value = pairKey(pair) + '-' + kept.id;
    try {
        await useEntityStore(kind.value).merge(kept.id, [gone.id]);
        isMergeOpen.value = false;
        await load();
    } catch (error) {
        toasts.showError(error);
    } finally {
        busyKey.value = null;
    }
}

//The two rows are not the same: the pair is saved and never listed again
async function markApart(pair) {
    busyKey.value = pairKey(pair);
    try {
        await saveRows('not-duplicates', [{ kind: kind.value, first_id: pair.first.id, second_id: pair.second.id }]);
        await load();
    } catch (error) {
        toasts.showError(error);
    } finally {
        busyKey.value = null;
    }
}
</script>
