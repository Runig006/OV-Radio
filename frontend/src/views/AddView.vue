<template>
    <section class="page add-view container-xxl">
        <div class="header">
            <h1 class="title">{{ t('radio.add.title') }}</h1>
        </div>
        <p v-if="types !== null && types.length === 0" class="message">{{ t('radio.add.noTypes') }}</p>

        <div class="panels">
            <form class="panel" @submit.prevent="send">
                <AppSheet :title="t('radio.add.sheet')" icon="plus">
                    <div class="body">
                        <SourceFields
                            v-model:type="type"
                            v-model:reference="reference"
                            :type-options="typeOptions"
                            :selected-type="selectedType"
                        />
                    </div>
                    <template #foot>
                        <button
                            type="submit"
                            class="btn btn-primary"
                            :class="{ loading: isSending }"
                            :disabled="isSending || selectedType === null || !isComplete"
                        >
                            {{ t('radio.add.send') }}
                        </button>
                    </template>
                </AppSheet>
            </form>

            <form class="panel" @submit.prevent="findFromFields">
                <AppSheet :title="t('radio.add.findSheet')" icon="list">
                    <div class="body">
                        <div class="dms-input-wrapper">
                            <input
                                v-model="findTitle"
                                type="text"
                                class="dms-input"
                                :placeholder="t('radio.add.findTitle')"
                                :aria-label="t('radio.add.findTitle')"
                                :disabled="isFinding"
                            >
                        </div>
                        <div class="dms-input-wrapper">
                            <input
                                v-model="findArtist"
                                type="text"
                                class="dms-input"
                                :placeholder="t('radio.add.findArtist')"
                                :aria-label="t('radio.add.findArtist')"
                                :disabled="isFinding"
                            >
                        </div>
                        <p v-if="isFinding" class="message">{{ t('radio.add.findSearching') }}</p>
                        <!-- One block per module: a failed one is its name and its error -->
                        <template v-else>
                            <div v-for="result in findResults" :key="result.module" class="found-module">
                                <p class="found-module-name">{{ moduleLabel(result.module) }}</p>
                                <p v-if="result.error !== undefined" class="found-module-error">{{ result.error }}</p>
                                <p v-else-if="result.songs.length === 0" class="found-module-empty">{{ t('radio.add.findNoSongs') }}</p>
                                <ul v-else class="found-songs">
                                    <li v-for="(song, index) in result.songs" :key="index" class="found-song">
                                        <span class="found-song-text">
                                            <span class="found-song-title">{{ song.title }}</span>
                                            <span class="found-song-facts">{{ factsText(song) }}</span>
                                        </span>
                                        <span v-if="song.deleted" class="found-badge">{{ t('radio.add.findInTrash') }}</span>
                                        <span v-else-if="song.id !== null" class="found-badge">{{ t('radio.add.findInLibrary') }}</span>
                                        <button
                                            v-if="song.deleted || song.id === null"
                                            type="button"
                                            class="btn btn-secondary"
                                            :class="{ loading: addingKey === result.module + ' ' + index }"
                                            :disabled="addingKey !== null"
                                            @click="addFound(result.module, index, song)"
                                        >
                                            {{ song.deleted ? t('radio.add.findRestore') : t('radio.add.findAdd') }}
                                        </button>
                                    </li>
                                </ul>
                            </div>
                        </template>
                    </div>
                    <template #foot>
                        <button
                            type="submit"
                            class="btn btn-primary"
                            :class="{ loading: isFinding }"
                            :disabled="isFinding || findTitle.trim() === ''"
                        >
                            {{ t('radio.add.findSearch') }}
                        </button>
                    </template>
                </AppSheet>
            </form>
        </div>

    </section>
</template>

<script setup>
import { onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from '../components/AppSheet.vue';
import SourceFields from '../components/SourceFields.vue';
import { addDownload } from '../api/downloads.js';
import { addFoundSong, findSongs } from '../api/songs.js';
import { moduleLabel } from '../i18n.js';
import { useSourceForm } from '../sourceForm.js';
import { useToastStore } from '../stores/toasts.js';
import { refText } from '../utils.js';

//Adds one download: the type of the source and its ref, drawn from the fields its module asks for. The backend answers
//202 {queued: true}, or {queued: false} when the same download is already in the queue; its errors (422 when the module
//cannot read the ref) go to a toast with the text it sends. The Finder sheet searches the songs the user wants in every module
//that finds songs and adds the one chosen: a row of the library has no button, one in the trash has a Restore one that adds it
const { t } = useI18n();
const toasts = useToastStore();
const { types, type, reference, selectedType, isComplete, typeOptions, loadTypes } = useSourceForm();
const isSending = ref(false);

//Add by Finder: what the user writes, the answer of every module that finds songs (null before the first search) and the
//song being added, as its module and place in the answer
const findTitle = ref('');
const findArtist = ref('');
const findResults = ref(null);
const isFinding = ref(false);
const addingKey = ref(null);

onMounted(loadTypes);

//Asks every module for the songs of the title and the artist; a module that fails says so in its own block
async function findFromFields() {
    isFinding.value = true;
    const artists = [];
    if (findArtist.value.trim() !== '') {
        artists.push(findArtist.value.trim());
    }
    try {
        const answer = await findSongs(findTitle.value.trim(), artists, null);
        findResults.value = answer.results;
    } catch (error) {
        toasts.showError(error);
    } finally {
        isFinding.value = false;
    }
}

//Adds the song the user chose; the row becomes one of the library
async function addFound(moduleName, index, song) {
    addingKey.value = moduleName + ' ' + index;
    const body = {
        id: song.id,
        title: song.title,
        artists: song.artists,
        album: song.album,
        duration: song.duration,
        external_ids: song.external_ids
    };
    try {
        const added = await addFoundSong(moduleName, body);
        song.id = added.id;
        song.file_status = added.file_status;
        song.deleted = false;
        toasts.showSuccess(t('radio.add.findAdded', { title: added.title }));
    } catch (error) {
        toasts.showError(error);
    } finally {
        addingKey.value = null;
    }
}

//Artists, album and length, the ones it has
function factsText(song) {
    const facts = [];
    if (song.artists.length > 0) {
        facts.push(song.artists.join(', '));
    }
    if (song.album !== null) {
        facts.push(song.album);
    }
    if (song.duration !== null) {
        facts.push(formatDuration(song.duration));
    }
    return facts.join(' · ');
}

function formatDuration(seconds) {
    const minutes = Math.floor(seconds / 60);
    return minutes + ':' + String(seconds % 60).padStart(2, '0');
}

async function send() {
    isSending.value = true;
    const body = { type: type.value, ref: reference.value };
    try {
        const result = await addDownload(body);
        const key = result.queued ? 'radio.add.queued' : 'radio.add.alreadyQueued';
        toasts.showSuccess(t(key, { text: refText(body.ref) }));
        reference.value = {};
    } catch (error) {
        toasts.showError(error);
    } finally {
        isSending.value = false;
    }
}
</script>
