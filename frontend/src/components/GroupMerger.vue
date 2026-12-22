<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('groups.mergeTitle', { name: group.name })"
        class="group-dialog group-merger-dialog"
        @update:model-value="setOpen"
    >
        <div v-if="modelValue" class="group-merger">
            <FieldRow label="groups.merge.search" name="search" wide>
                <GeneralInput
                    v-model="search"
                    name="search"
                    :aria-label="t('groups.merge.search')"
                />
            </FieldRow>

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
                            <img v-if="row.image" :src="row.image" alt="">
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
import FieldRow from './form/FieldRow.vue';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import { useArtistsStore, useEntityStore } from '../stores/library.js';
import { getApiErrorText } from '../errorTexts.js';

//Wait for the typing to stop before asking the API
const SEARCH_DELAY_MS = 300;
//Groups found at most
const MAX_FOUND = 20;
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
    const count = gone.song_count ?? 0;
    return t('groups.merge.text', {
        gone: gone.name,
        kept: kept.name,
        count: count
    }, count);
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

//The groups of the kind that match the text, by their name or their aliases, without this one
async function runSearch() {
    const text = search.value.trim();
    searchNumber += 1;
    const asked = searchNumber;
    if (text === '') {
        found.value = [];
        return;
    }
    try {
        const rows = await useEntityStore(props.kind).search(text, MAX_FOUND);
        if (asked !== searchNumber) {
            return;
        }
        found.value = rows.filter(function (row) {
            return row.id !== props.group.id;
        });
    } catch (error) {
        if (asked === searchNumber) {
            errorMessage.value = getApiErrorText(error);
        }
    }
}

function isPicked(row) {
    return picked.value !== null && picked.value.id === row.id;
}

//The group picked: by default the one with more songs stays; on a tie, the current one
function pick(row) {
    picked.value = row;
    errorMessage.value = null;
    if ((row.song_count ?? 0) > (props.group.song_count ?? 0)) {
        keptId.value = row.id;
    } else {
        keptId.value = props.group.id;
    }
}

function keep(id) {
    keptId.value = id;
}

//The line under a found group: its songs, and for an album its artists and year
function subtitleOf(row) {
    const parts = [countText(row.song_count ?? 0)];
    if (props.kind === 'albums') {
        const names = [];
        for (const artistId of row.artist_ids) {
            const artistRow = artistsStore.byId[artistId];
            if (artistRow !== undefined) {
                names.push(artistRow.name);
            }
        }
        if (names.length > 0) {
            parts.push(names.join(', '));
        }
        if (row.year !== null) {
            parts.push(String(row.year));
        }
    }
    return parts.join(' · ');
}

function countText(count) {
    return t('groups.songs', { count: count }, count);
}

//Merges the gone group into the kept one; the page of the gone one goes to the kept one
async function merge() {
    const kept = keptRow.value;
    const gone = goneRow.value;
    isMerging.value = true;
    errorMessage.value = null;
    try {
        await useEntityStore(props.kind).merge(kept.id, [gone.id]);
    } catch (error) {
        errorMessage.value = getApiErrorText(error);
        return;
    } finally {
        isMerging.value = false;
    }
    setOpen(false);
    if (kept.id !== props.group.id) {
        router.replace({ name: ROUTE_NAMES[props.kind], params: { id: kept.id } });
    }
}

function setOpen(isOpen) {
    emit('update:modelValue', isOpen);
}
</script>
