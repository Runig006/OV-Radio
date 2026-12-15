<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('groups.mergeTitle', { name: group.name })"
        class="group-dialog group-merger-dialog"
        @update:model-value="setOpen"
    >
        <div v-if="modelValue" class="group-merger">
            <GeneralInput
                v-model="search"
                name="search"
                label="groups.merge.search"
                :aria-label="t('groups.merge.search')"
            />

            <ul v-if="found.length > 0" class="results">
                <li v-for="row in found" :key="row.id">
                    <button
                        type="button"
                        class="result"
                        :class="{ picked: isPicked(row) }"
                        :aria-pressed="isPicked(row)"
                        @click="pick(row)"
                    >
                        <span class="thumb" :class="{ contain: kind === 'albums' }">
                            <img v-if="row.image !== null" :src="row.image" alt="">
                        </span>
                        <span class="text">
                            <span class="name">{{ row.name }}</span>
                            <span class="sub">{{ subtitleOf(row) }}</span>
                        </span>
                    </button>
                </li>
            </ul>
            <p v-else-if="search.trim() !== ''" class="message">{{ t('groups.merge.nothing') }}</p>

            <section v-if="picked !== null" class="choose">
                <p class="question">{{ t('groups.merge.whoStays') }}</p>
                <div class="choices" role="group" :aria-label="t('groups.merge.whoStays')">
                    <button
                        v-for="row in choices"
                        :key="row.id"
                        type="button"
                        class="btn choice"
                        :class="keptId === row.id ? 'btn-primary' : 'btn-secondary'"
                        :aria-pressed="keptId === row.id"
                        @click="keep(row.id)"
                    >
                        <span class="name">{{ row.name }}</span>
                        <span class="sub">{{ countText(row.song_count) }}</span>
                    </button>
                </div>
                <p class="summary">{{ summaryText }}</p>
            </section>

            <p v-if="errorMessage !== null" class="problem">{{ errorMessage }}</p>
        </div>
        <template #actions>
            <button type="button" class="btn btn-secondary" :disabled="isMerging" @click="setOpen(false)">
                {{ t('groups.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-danger"
                :class="{ loading: isMerging }"
                :disabled="picked === null || isMerging"
                @click="merge"
            >
                <i class="fa-solid fa-object-group" aria-hidden="true"></i>
                {{ t('groups.merge.submit') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import AppDialog from './AppDialog.vue';
import GeneralInput from './form/GeneralInput.vue';
import { listEntities, mergeEntities } from '../api/library.js';
import { useArtistsStore, useEntityStore } from '../stores/entities.js';
import { getApiErrorText } from '../errorTexts.js';

//Wait for the typing to stop before asking the API
const SEARCH_DELAY_MS = 300;
//The page of each kind of group
const ROUTE_NAMES = {
    artists: 'library-artist',
    albums: 'library-album',
    genres: 'library-genre'
};

const props = defineProps({
    //Whether it is open: v-model
    modelValue: { type: Boolean, default: false },
    //artists, albums or genres
    kind: { type: String, required: true },
    //The group this one is merged with, as the store has it
    group: { type: Object, required: true }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const router = useRouter();
const artistsStore = useArtistsStore();
const search = ref('');
const found = ref([]);
const picked = ref(null);
const keptId = ref(null);
const isMerging = ref(false);
const errorMessage = ref(null);
let searchTimer = null;
//Each search has a number: an answer for an older text is dropped
let searchNumber = 0;

//The two groups of the merge: the one that stays, and the one that goes
const choices = computed(function () {
    if (picked.value === null) {
        return [];
    }
    return [props.group, picked.value];
});

const keptRow = computed(function () {
    if (picked.value === null) {
        return null;
    }
    if (keptId.value === props.group.id) {
        return props.group;
    }
    return picked.value;
});

const goneRow = computed(function () {
    if (picked.value === null) {
        return null;
    }
    if (keptId.value === props.group.id) {
        return picked.value;
    }
    return props.group;
});

const summaryText = computed(function () {
    const gone = goneRow.value;
    const kept = keptRow.value;
    return t('groups.merge.text', {
        gone: gone.name,
        kept: kept.name,
        count: gone.song_count
    }, gone.song_count);
});

//Starts again each time it opens
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        search.value = '';
        found.value = [];
        picked.value = null;
        keptId.value = null;
        errorMessage.value = null;
    }
});

//Waits for the typing to stop, then asks the API for the groups of the kind
watch(search, function () {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(runSearch, SEARCH_DELAY_MS);
});

//The groups of the kind that match the text, without this one
async function runSearch() {
    const text = search.value.trim();
    searchNumber += 1;
    const asked = searchNumber;
    if (text === '') {
        found.value = [];
        return;
    }
    try {
        const answer = await listEntities(props.kind, {
            search: text,
            limit: 20
        });
        if (asked !== searchNumber) {
            return;
        }
        found.value = answer.data.filter(function (row) {
            return row.id !== props.group.id;
        });
        if (props.kind === 'albums') {
            showArtistsOf(found.value);
        }
    } catch (error) {
        if (asked === searchNumber) {
            errorMessage.value = getApiErrorText(error);
        }
    }
}

//The artists of the albums found are asked for, so their rows can say who sings them
function showArtistsOf(rows) {
    const artistIds = [];
    for (const row of rows) {
        artistIds.push(row.extras.artist_id);
    }
    const asking = artistsStore.ensure(artistIds);
    asking.catch(function () {});
}

function isPicked(row) {
    return picked.value !== null && picked.value.id === row.id;
}

//The group picked: by default the one with more songs stays; on a tie, the current one
function pick(row) {
    picked.value = row;
    errorMessage.value = null;
    if (row.song_count > props.group.song_count) {
        keptId.value = row.id;
    } else {
        keptId.value = props.group.id;
    }
}

function keep(id) {
    keptId.value = id;
}

//The line under a found group: its songs, and for an album its artist and year
function subtitleOf(row) {
    const parts = [countText(row.song_count)];
    if (props.kind === 'albums') {
        const artistRow = artistsStore.byId[row.extras.artist_id];
        if (artistRow !== undefined) {
            parts.push(artistRow.name);
        }
        if (row.extras.year !== null) {
            parts.push(String(row.extras.year));
        }
    }
    return parts.join(' · ');
}

function countText(count) {
    return t('groups.songs', { count: count }, count);
}

//Merges the gone group into the kept one; the events socket moves the lists, and the page of the gone one goes to the kept one
async function merge() {
    const kept = keptRow.value;
    const gone = goneRow.value;
    isMerging.value = true;
    errorMessage.value = null;
    try {
        const answer = await mergeEntities(props.kind, kept.id, [gone.id]);
        const store = useEntityStore(props.kind);
        store.put([answer]);
    } catch (error) {
        errorMessage.value = getApiErrorText(error);
        return;
    } finally {
        isMerging.value = false;
    }
    setOpen(false);
    //The page of the group that went away is not there any more: the kept one takes its place
    if (kept.id !== props.group.id) {
        router.replace({ name: ROUTE_NAMES[props.kind], params: { id: kept.id } });
    }
}

function setOpen(isOpen) {
    emit('update:modelValue', isOpen);
}
</script>
