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
                    :disabled="isSearching || answer !== null"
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
                        :disabled="hasArtists || isSearching || answer !== null"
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
                        :disabled="hasAlbum || isSearching || answer !== null"
                    >
                </div>
            </div>
            <button
                type="submit"
                class="btn btn-secondary find-search"
                :class="{ loading: isSearching }"
                :disabled="isSearching || isSending || answer !== null"
            >
                <i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i> {{ t('app.find.search') }}
            </button>
        </form>
        <p v-if="searchError !== null" class="problem">
            {{ getApiErrorText(searchError) }}
        </p>
        <p v-else-if="isSearching" class="message">{{ t('app.find.searching') }}</p>
        <p v-else-if="finderName !== null && candidates.length === 0" class="message">{{ t('app.find.none') }}</p>
        <template v-else-if="candidates.length > 0">
            <p class="message">
                {{ t('app.find.from', { module: finderName, count: candidates.length }, candidates.length) }}
            </p>
            <div class="find-candidates" role="radiogroup" :aria-label="t('app.find.title')">
                <label v-for="candidate in candidates" :key="candidateKey(candidate)" class="candidate">
                    <input
                        v-model="pickedKey"
                        type="radio"
                        name="find-candidate"
                        :value="candidateKey(candidate)"
                        :disabled="isSending || answer !== null"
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
        </template>
        <p v-if="answer !== null" class="message">{{ t('app.find.queued') }}</p>
        <p v-if="sendError !== null" class="problem">
            {{ getApiErrorText(sendError) }}
        </p>

        <template #actions>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ answer === null ? t('app.find.cancel') : t('app.find.close') }}
            </button>
            <button
                v-if="answer === null"
                type="button"
                class="btn btn-primary"
                :class="{ loading: isSending }"
                :disabled="isSearching || isSending || pickedCandidate === null"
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
import { getApiErrorText } from '../errorTexts.js';
import { buildExternalUrl } from '../externalLinks.js';
import { useAlbumsStore, useArtistsStore } from '../stores/library.js';
import { useExternalKeysStore } from '../stores/externalKeys.js';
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
//The module that searched and its candidates, best first; the key of the one picked among them
const finderName = ref(null);
const candidates = ref([]);
const pickedKey = ref(null);
const isSearching = ref(false);
const searchError = ref(null);
const isSending = ref(false);
const sendError = ref(null);
//What the backend answered once the candidate went: {queued}
const answer = ref(null);

//When an artist is picked, the text is not sent
const hasArtists = computed(function () {
    return artists.value.length > 0;
});

//When an album is picked, the text is not sent
const hasAlbum = computed(function () {
    return album.value !== null;
});

const pickedCandidate = computed(function () {
    for (const candidate of candidates.value) {
        if (candidateKey(candidate) === pickedKey.value) {
            return candidate;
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
        answer.value = null;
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

function candidateKey(candidate) {
    return candidate.provider + ' ' + candidate.external_id;
}

function candidateUrl(candidate) {
    return buildExternalUrl(externalKeys.keys ?? [], candidate.provider, candidate.external_id);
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

//Empties what the last search and send showed
function clearResults() {
    searchError.value = null;
    sendError.value = null;
    finderName.value = null;
    candidates.value = [];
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
    if (isSearching.value || isSending.value || answer.value !== null) {
        return;
    }
    searchSong(queryFromFields());
}

//Asks the module for the candidates; the user picks one, none is picked already
async function searchSong(query) {
    isSearching.value = true;
    clearResults();
    try {
        const found = await findSongCandidates(openedId.value, query);
        finderName.value = found.module;
        candidates.value = found.candidates;
    } catch (error) {
        searchError.value = error;
    } finally {
        isSearching.value = false;
    }
}

//The module writes the candidate into the song and meta looks at it again; the dialog stays to say so
async function pickCandidate() {
    const candidate = pickedCandidate.value;
    if (candidate === null) {
        return;
    }
    isSending.value = true;
    sendError.value = null;
    try {
        answer.value = await pickSongCandidate(openedId.value, finderName.value, candidate.provider, candidate.external_id);
    } catch (error) {
        sendError.value = error;
    } finally {
        isSending.value = false;
    }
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
