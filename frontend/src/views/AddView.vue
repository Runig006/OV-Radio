<template>
    <section class="page add-view container-xxl">
        <PageHeader :title="t('radio.add.title')" />
        <StateMessage v-if="forms !== null && forms.length === 0" :text="t('radio.add.noTypes')" />

        <div class="panels">
            <form class="panel" @submit.prevent="send">
                <AppSheet :title="t('radio.add.sheet')" icon="plus">
                    <div class="body">
                        <SourceFields
                            v-model:form-index="formIndex"
                            v-model:reference="reference"
                            :form-options="formOptions"
                            :selected-form="selectedForm"
                        />
                    </div>
                    <template #foot>
                        <button
                            type="submit"
                            class="btn btn-primary"
                            :class="{ loading: isSending }"
                            :disabled="isSending || selectedForm === null || !isComplete"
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
                        <!-- The library first, then one block per module: a failed one is its name and its error.
                             While it searches the ring of the search key says so, and the old results go -->
                        <template v-if="!isFinding && findLibrary !== null">
                            <FoundModule :name="t('radio.add.findLibrary')" :songs="findLibrary" is-library />
                            <FoundModule
                                v-for="result in findResults"
                                :key="result.module"
                                :name="moduleLabel(result.module)"
                                :error="result.error ?? null"
                                :songs="result.songs ?? []"
                            >
                                <template #default="{ song, index }">
                                    <FoundSong :song="song">
                                        <IconButton
                                            v-if="song.deleted || song.song_id === null"
                                            :icon="song.deleted ? 'trash-can-arrow-up' : 'plus'"
                                            :label="song.deleted ? t('radio.add.findRestore') : t('radio.add.findAdd')"
                                            :disabled="addingKey !== null"
                                            :is-busy="addingKey === result.module + ' ' + index"
                                            @click="addFound(result.module, index, song)"
                                        />
                                    </FoundSong>
                                </template>
                            </FoundModule>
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
import { findSongs, restoreSongs } from '../api/songs.js';
import { moduleLabel } from '../i18n.js';
import { useSourceForm } from '../sourceForm.js';
import { useToastStore } from '../stores/toasts.js';
import { refText } from '../utils.js';
import FoundModule from '../components/FoundModule.vue';
import FoundSong from '../components/FoundSong.vue';
import IconButton from '../components/IconButton.vue';
import PageHeader from '../components/PageHeader.vue';
import StateMessage from '../components/StateMessage.vue';

//Adds one download: the form of the source and its ref, drawn from the fields the form asks for. The backend answers
//202 {queued: true}, or {queued: false} when the same download is already in the queue; its errors (422 when no module
//can read the ref) go to a toast with the text it sends. The Finder sheet searches the songs the user wants in the
//library and in every module that finds songs: a song found is added as any download, with its source and its hint; one
//the library has has no button, and one in the trash has a Restore one that brings it back
const { t } = useI18n();
const toasts = useToastStore();
const { forms, formIndex, reference, selectedForm, isComplete, formOptions, loadForms } = useSourceForm();
const isSending = ref(false);

//Add by Finder: what the user writes, the songs of the library and the answer of every module that finds songs (null
//before the first search) and the song being added, as its module and place in the answer
const findTitle = ref('');
const findArtist = ref('');
const findLibrary = ref(null);
const findResults = ref(null);
const isFinding = ref(false);
const addingKey = ref(null);

onMounted(loadForms);

//Asks every module for the songs of the title and the artist; a module that fails says so in its own block
async function findFromFields() {
    isFinding.value = true;
    const artists = [];
    if (findArtist.value.trim() !== '') {
        artists.push(findArtist.value.trim());
    }
    try {
        const answer = await findSongs(findTitle.value.trim(), artists, null);
        findLibrary.value = answer.library;
        findResults.value = answer.results;
    } catch (error) {
        toasts.showError(error);
    } finally {
        isFinding.value = false;
    }
}

//Queues the download of the song the user chose, or brings back the one of the trash; each says what happened
async function addFound(moduleName, index, song) {
    addingKey.value = moduleName + ' ' + index;
    try {
        if (song.deleted) {
            const restored = await restoreSongs([song.song_id]);
            song.deleted = !restored.restored.includes(song.song_id);
            if (song.deleted) {
                toasts.showError(new Error(t('radio.add.findNotRestored', { title: song.title })));
            } else {
                toasts.showSuccess(t('radio.add.findRestored', { title: song.title }));
            }
        } else {
            const body = {
                type: song.source.type,
                ref: song.source.ref,
                hint: song.hint
            };
            const answer = await addDownload(body);
            if (answer.queued) {
                toasts.showSuccess(t('radio.add.findAdded', { title: song.title }));
            } else {
                toasts.showSuccess(t('radio.add.findAlreadyQueued', { title: song.title }));
            }
        }
    } catch (error) {
        toasts.showError(error);
    } finally {
        addingKey.value = null;
    }
}

async function send() {
    isSending.value = true;
    const body = { type: selectedForm.value.type, ref: reference.value };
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
