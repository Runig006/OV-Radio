<template>
    <section class="duplicates-view">
        <AppSheet
            :title="t('groups.duplicates.title')"
            icon="list"
            :note="noteText"
            :intro="t('groups.duplicates.intro')"
        >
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
                <StateMessage v-if="hasLoadFailed" can-retry is-inline @retry="load" />
                <AppLoading v-else-if="pairs === null" />
                <StateMessage v-else-if="pairs.length === 0" :text="t('groups.duplicates.none')" is-inline />
                <ul v-else class="pairs">
                    <li v-for="pair in pairs" :key="pairKey(pair)" class="pair">
                        <div v-for="row in [pair.first, pair.second]" :key="row.id" class="row">
                            <EntityRowInfo :kind="kind" :row="row" has-aliases is-cut>
                                <template #name>
                                    <button
                                        v-if="kind === 'songs'"
                                        type="button"
                                        class="name link"
                                        @click="openSong(row)"
                                    >
                                        {{ nameOfRow(kind, row) }}
                                    </button>
                                    <RouterLink
                                        v-else
                                        class="name"
                                        :to="{ name: GROUP_ROUTE_NAMES[kind], params: { id: row.id } }"
                                    >
                                        {{ nameOfRow(kind, row) }}
                                    </RouterLink>
                                </template>
                            </EntityRowInfo>
                            <IconButton
                                v-if="canManage"
                                class="keep"
                                icon="object-group"
                                :label="t('groups.duplicates.keep')"
                                :disabled="busyKey !== null"
                                :is-busy="busyKey === pairKey(pair) + '-' + row.id"
                                @click="merge(pair, row)"
                            />
                        </div>
                        <IconButton
                            v-if="canManage"
                            class="apart"
                            icon="not-equal"
                            :label="t('groups.duplicates.notSame')"
                            :disabled="busyKey !== null"
                            :is-busy="busyKey === pairKey(pair)"
                            @click="markApart(pair)"
                        />
                    </li>
                </ul>
                <div v-if="total > PAGE_SIZE" class="pager">
                    <IconButton
                        icon="chevron-left"
                        :label="t('groups.duplicates.previous')"
                        :disabled="offset === 0 || isLoading"
                        @click="goTo(offset - PAGE_SIZE)"
                    />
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
        <ConfirmDialog
            v-model="isMergeOpen"
            :title="t('groups.duplicates.mergeTitle')"
            :confirm-text="t('groups.duplicates.merge')"
            :is-danger="false"
            :disabled="busyKey !== null"
            @confirm="confirmMerge"
        >
            <MergeSides
                v-if="mergeAsk"
                :kind="kind"
                :rows="[mergeAsk.kept, mergeAsk.gone]"
                :kept-id="mergeAsk.kept.id"
            />
        </ConfirmDialog>
    </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import ConfirmDialog from '../components/ConfirmDialog.vue';
import AppLoading from '../components/AppLoading.vue';
import AppSheet from '../components/AppSheet.vue';
import EntityRowInfo from '../components/EntityRowInfo.vue';
import IconButton from '../components/IconButton.vue';
import MergeSides from '../components/MergeSides.vue';
import { GROUP_ROUTE_NAMES, nameOfRow } from '../rowTexts.js';
import { listDuplicates, saveRows } from '../api/crud.js';
import { useAuthStore } from '../stores/auth.js';
import { useAlbumsStore, useArtistsStore, useEntityStore } from '../stores/library.js';
import { useSongWindowStore } from '../stores/songWindow.js';
import { useToastStore } from '../stores/toasts.js';
import StateMessage from '../components/StateMessage.vue';

//The pairs of rows that look like the same one, kind by kind and a page at a time from QUERY /<kind>/duplicates: one
//of the two is kept and the other merged into it, or they are marked apart and never shown again
const KINDS = ['artists', 'albums', 'songs', 'genres'];
const PAGE_SIZE = 20;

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

const canManage = computed(function () {
    return auth.canEditLibrary;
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
