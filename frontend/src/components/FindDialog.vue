<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('app.find.title')"
        class="find-dialog"
        @update:model-value="setOpen"
    >
        <p>{{ t('app.find.text') }}</p>
        <form class="find-query" @submit.prevent="searchFromFields">
            <div class="dms-input-wrapper find-full">
                <input
                    v-model="title"
                    type="text"
                    class="dms-input"
                    :placeholder="t('app.find.titlePlaceholder')"
                    :aria-label="t('app.find.titleLabel')"
                    :disabled="isSearching"
                >
            </div>
            <div class="find-pair">
                <div class="find-field">
                    <span class="find-label">{{ t('app.find.artistsLabel') }}</span>
                    <SelectInput
                        v-model="artists"
                        name="findArtists"
                        multiple
                        allow-empty
                        :simple-value="false"
                        value-by="id"
                        text-by="name"
                        :options="searchArtists"
                        :aria-label="t('app.find.artistsLabel')"
                    />
                </div>
                <div class="dms-input-wrapper">
                    <span class="find-label">{{ t('app.find.artistTextLabel') }}</span>
                    <input
                        v-model="artistText"
                        type="text"
                        class="dms-input"
                        :placeholder="t('app.find.artistTextPlaceholder')"
                        :aria-label="t('app.find.artistTextLabel')"
                        :disabled="hasArtists || isSearching"
                    >
                </div>
            </div>
            <div class="find-pair">
                <div class="find-field">
                    <span class="find-label">{{ t('app.find.albumLabel') }}</span>
                    <SelectInput
                        v-model="album"
                        name="findAlbum"
                        allow-empty
                        :simple-value="false"
                        value-by="id"
                        text-by="name"
                        :options="searchAlbums"
                        :aria-label="t('app.find.albumLabel')"
                    />
                </div>
                <div class="dms-input-wrapper">
                    <span class="find-label">{{ t('app.find.albumTextLabel') }}</span>
                    <input
                        v-model="albumText"
                        type="text"
                        class="dms-input"
                        :placeholder="t('app.find.albumTextPlaceholder')"
                        :aria-label="t('app.find.albumTextLabel')"
                        :disabled="hasAlbum || isSearching"
                    >
                </div>
            </div>
            <button
                type="submit"
                class="btn btn-secondary find-search"
                :class="{ loading: isSearching }"
                :disabled="isSearching || isSending"
            >
                <i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i> {{ t('app.find.search') }}
            </button>
        </form>
        <p v-if="isSearching" class="message">{{ t('app.find.searching') }}</p>
        <!-- One block per module: a failed one is only its name and its error; the others fold, open at the start -->
        <template v-else>
            <template v-for="result in results" :key="result.module">
                <p v-if="result.error !== null" class="find-module find-module-head">
                    <span class="find-module-name">{{ moduleLabel(result.module) }}</span>
                    <span class="find-module-error">{{ result.error }}</span>
                </p>
                <details v-else class="find-module" open>
                    <summary class="find-module-head">
                        <span class="find-module-name">{{ moduleLabel(result.module) }}</span>
                        <span>{{ t('app.find.from', { count: result.candidates.length }, result.candidates.length) }}</span>
                    </summary>
                    <div
                        v-if="result.candidates.length > 0"
                        class="find-candidates"
                        role="radiogroup"
                        :aria-label="moduleLabel(result.module)"
                    >
                        <label v-for="candidate in result.candidates" :key="candidateKey(result.module, candidate)" class="candidate">
                            <input
                                v-model="pickedKey"
                                type="radio"
                                name="find-candidate"
                                :value="candidateKey(result.module, candidate)"
                                :disabled="isSending"
                            >
                            <span class="candidate-text">
                                <span class="candidate-title">{{ candidate.title }}</span>
                                <span class="candidate-facts">{{ factsText(candidate) }}</span>
                                <span v-if="candidate.note" class="candidate-note">{{ candidate.note }}</span>
                            </span>
                            <a
                                v-if="candidateUrl(candidate) !== null"
                                class="candidate-link"
                                :href="candidateUrl(candidate)"
                                target="_blank"
                                rel="noopener"
                                :title="t('app.find.open')"
                                :aria-label="t('app.find.open')"
                            >
                                <i class="fa-solid fa-arrow-up-right-from-square" aria-hidden="true"></i>
                            </a>
                        </label>
                    </div>
                </details>
            </template>
        </template>

        <template #actions>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ t('app.find.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-primary"
                :class="{ loading: isSending }"
                :disabled="isSearching || isSending || picked === null"
                @click="pickCandidate"
            >
                <i class="fa-solid fa-check" aria-hidden="true"></i> {{ t('app.find.confirm') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import AppDialog from './AppDialog.vue';
import { findSongCandidates, pickSongCandidate } from '../api/songs.js';
import { moduleLabel } from '../i18n.js';
import { useAlbumsStore, useArtistsStore } from '../stores/library.js';
import { useExternalKeysStore } from '../stores/externalKeys.js';
import { useToastStore } from '../stores/toasts.js';
import { makeSearch, formRows } from '../utils.js';

const props = defineProps({
    //Whether it is open: v-model
    modelValue: {
        type: Boolean,
        default: false
    },
    //The song as the songs store has it
    song: {
        type: Object,
        required: true
    }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const toasts = useToastStore();
const externalKeys = useExternalKeysStore();
externalKeys.loadExternalKeys();
const albumsStore = useAlbumsStore();
const artistsStore = useArtistsStore();

//The suggestions of each select: the rows of the library that match the text typed
const searchArtists = makeSearch(artistsStore);
const searchAlbums = makeSearch(albumsStore);

//What the user sees: prefilled with the song, sure when picked from the library and a guess when written
const title = ref('');
const artists = ref([]);
const artistText = ref('');
const album = ref(null);
const albumText = ref('');
//The id the dialog was opened with: it stays if the window moves to another song meanwhile
const openedId = ref(null);
//One answer per module that finds songs: {module, candidates best first, error}; the key of the candidate picked among
//all of them
const results = ref([]);
const pickedKey = ref(null);
const isSearching = ref(false);
const isSending = ref(false);

//When an artist is picked, the text is not sent
const hasArtists = computed(function () {
    return artists.value.length > 0;
});

//When an album is picked, the text is not sent
const hasAlbum = computed(function () {
    return album.value !== null;
});

//The candidate picked, with the module it came from: {module, candidate}
const picked = computed(function () {
    for (const result of results.value) {
        for (const candidate of result.candidates) {
            if (candidateKey(result.module, candidate) === pickedKey.value) {
                return { module: result.module, candidate: candidate };
            }
        }
    }
    return null;
});

//The form starts again each time it opens: filled with the song, no search yet
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        openedId.value = props.song.id;
        fill();
        clearResults();
    }
});

function fill() {
    const song = props.song;
    title.value = song.title;
    artists.value = formRows(artistsStore.byId, song.artist_ids);
    artistText.value = '';
    const albumRows = formRows(albumsStore.byId, song.album_id === null ? [] : [song.album_id]);
    album.value = albumRows.length === 0 ? null : albumRows[0];
    albumText.value = '';
}

function setOpen(value) {
    emit('update:modelValue', value);
}

//Two modules may answer the same id: the module is part of the key
function candidateKey(moduleName, candidate) {
    return moduleName + ' ' + candidate.provider + ' ' + candidate.key_type + ' ' + candidate.external_id;
}

function candidateUrl(candidate) {
    return candidate.url;
}

//Artists, album, year and length, the ones it has
function factsText(candidate) {
    const facts = [];
    if (candidate.artists.length > 0) {
        facts.push(candidate.artists.join(', '));
    }
    if (candidate.album !== null) {
        facts.push(candidate.album);
    }
    if (candidate.year !== null) {
        facts.push(String(candidate.year));
    }
    if (candidate.duration !== null) {
        facts.push(formatDuration(candidate.duration));
    }
    return facts.join(' · ');
}

function formatDuration(seconds) {
    const minutes = Math.floor(seconds / 60);
    return minutes + ':' + String(seconds % 60).padStart(2, '0');
}

//Empties what the last search showed
function clearResults() {
    results.value = [];
    pickedKey.value = null;
}

//What the fields say: a picked row is an id (sure), a written text is a guess
function queryFromFields() {
    const query = {
        title: textOrNull(title.value),
        artist_ids: idsOf(artists.value),
        artist: hasArtists.value ? null : textOrNull(artistText.value),
        album_id: hasAlbum.value ? album.value.id : null,
        album: hasAlbum.value ? null : textOrNull(albumText.value)
    };
    return query;
}

function searchFromFields() {
    if (isSearching.value || isSending.value) {
        return;
    }
    searchSong(queryFromFields());
}

//Asks every module for its candidates; the user picks one, none is picked already. A module that fails says so in its
//own block, the others still show theirs
async function searchSong(query) {
    isSearching.value = true;
    clearResults();
    try {
        results.value = await findSongCandidates(openedId.value, query);
    } catch (error) {
        toasts.showError(error);
    } finally {
        isSearching.value = false;
    }
}

//The module writes the candidate into the song and meta looks at it again; the dialog closes and a toast says so
async function pickCandidate() {
    if (picked.value === null) {
        return;
    }
    const candidate = picked.value.candidate;
    isSending.value = true;
    try {
        await pickSongCandidate(openedId.value, picked.value.module, candidate.provider, candidate.key_type, candidate.external_id);
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isSending.value = false;
    }
    toasts.showSuccess(t('app.find.queued'));
    setOpen(false);
}

function idsOf(rows) {
    const ids = [];
    for (const row of rows) {
        ids.push(row.id);
    }
    return ids;
}

//An empty text is null
function textOrNull(text) {
    const trimmed = text.trim();
    if (trimmed === '') {
        return null;
    }
    return trimmed;
}
</script>
