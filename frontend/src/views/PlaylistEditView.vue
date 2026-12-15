<template>
    <section class="page playlist-edit-view container-xxl">
        <div class="header">
            <h1 class="title">{{ id === null ? t('app.playlists.new') : t('app.playlists.edit') }}</h1>
        </div>
        <p v-if="loadError !== null" class="message error">
            {{ getApiErrorText(loadError) }}
        </p>
        <Form v-else-if="isReady" ref="form" class="form" @submit="submit">
            <div class="columns">
                <AppSheet class="data" :title="t('app.playlists.data')" icon="list">
                    <FieldRow label="app.playlists.name" name="name" wide>
                        <GeneralInput
                            v-model="name"
                            name="name"
                            rules="required|max:255"
                            :aria-label="t('app.playlists.name')"
                            :custom-validation-texts="{ fieldLabel: 'app.playlists.name' }"
                        />
                    </FieldRow>
                    <FieldRow label="app.playlists.public" name="public">
                        <CheckBoxInput
                            v-model="isPublic"
                            name="public"
                            switch
                            :aria-label="t('app.playlists.public')"
                            :custom-validation-texts="{ fieldLabel: 'app.playlists.public' }"
                        />
                    </FieldRow>
                    <FieldRow label="app.playlists.syncInterval" name="sync_interval_hours" wide>
                        <SelectInput
                            v-model="syncInterval"
                            name="sync_interval_hours"
                            :aria-label="t('app.playlists.syncInterval')"
                            :custom-validation-texts="{ fieldLabel: 'app.playlists.syncInterval' }"
                            :options="intervalOptions"
                        />
                    </FieldRow>
                </AppSheet>

                <AppSheet
                    class="sources"
                    :title="t('app.playlists.sources')"
                    icon="disc"
                    :note="t('app.playlists.sourceTotal', { total: sources.length }, sources.length)"
                    :intro="t('app.playlists.sourcesHint')"
                >
                    <ul v-if="sources.length > 0" class="source-list">
                        <li
                            v-for="(source, index) in sources"
                            :key="source.key"
                            class="source"
                        >
                            <span class="lcd-tag">{{ index + 1 }}</span>
                            <GeneralInput
                                v-model="source.reference"
                                :name="'sources.' + index + '.reference'"
                                rules="required"
                                :placeholder="t('app.playlists.placeholder')"
                                :aria-label="t('app.playlists.reference') + ' ' + (index + 1)"
                                :custom-validation-texts="{ fieldLabel: 'app.playlists.reference' }"
                            />
                            <button
                                type="button"
                                class="btn btn-danger btn-icon"
                                :title="t('app.playlists.removeSource')"
                                :aria-label="t('app.playlists.removeSource')"
                                @click="removeSource(index)"
                            >
                                <i class="fa-solid fa-trash" aria-hidden="true"></i>
                            </button>
                            <div class="options">
                                <span v-if="source.type" class="lcd-tag dim">{{ getTypeLabel(source.type) }}</span>
                                <div class="sync">
                                    <span class="sync-name">{{ t('app.playlists.syncRemovals') }}</span>
                                    <p class="sync-hint">{{ t('app.playlists.syncRemovalsHint') }}</p>
                                </div>
                                <CheckBoxInput
                                    v-model="source.sync_removals"
                                    :name="'sources.' + index + '.sync_removals'"
                                    switch
                                    :aria-label="t('app.playlists.syncRemovals')"
                                />
                            </div>
                        </li>
                    </ul>
                    <div v-else class="body">
                        <p class="notice">
                            <span class="lcd-tag dim">{{ t('app.form.nothing') }}</span>
                            <span>{{ t('app.playlists.noSources') }}</span>
                        </p>
                    </div>
                    <template #foot>
                        <button type="button" class="btn btn-secondary" @click="addSource">
                            <i class="fa-solid fa-plus"></i> {{ t('app.playlists.addSource') }}
                        </button>
                    </template>
                </AppSheet>
            </div>

            <p v-if="errorMessage !== null" class="notice">
                <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                <span>{{ errorMessage }}</span>
            </p>
            <SaveBar
                :text="saveBarText"
                :is-lit="isLit"
                :is-saving="isSubmitting"
                :save-text="t('app.playlists.save')"
                :cancel-text="t('app.playlists.cancel')"
                @cancel="router.push(backRoute)"
            />
        </Form>

        <AppDialog v-model="isRemovalOpen" :title="t('app.playlists.removedTitle')">
            <p class="hint">{{ t('app.playlists.removedHint') }}</p>
            <fieldset v-for="source in removedSources" :key="source.id" class="removed">
                <legend>{{ getSourceLine(source) }}</legend>
                <label class="choice">
                    <input v-model="removedChoices[source.id]" type="radio" :name="'removed-' + source.id" value="keep">
                    {{ t('app.playlists.keepSongs') }}
                </label>
                <label class="choice">
                    <input v-model="removedChoices[source.id]" type="radio" :name="'removed-' + source.id" value="remove">
                    {{ t('app.playlists.removeSongs') }}
                </label>
            </fieldset>
            <template #actions>
                <button type="button" class="btn btn-secondary" @click="isRemovalOpen = false">
                    {{ t('app.playlists.cancel') }}
                </button>
                <button
                    type="button"
                    class="btn btn-primary"
                    :class="{ loading: isSubmitting }"
                    :disabled="isSubmitting"
                    @click="confirmRemoval"
                >
                    {{ t('app.playlists.save') }}
                </button>
            </template>
        </AppDialog>
    </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import { Form } from 'vee-validate';
import AppDialog from '../components/AppDialog.vue';
import AppSheet from '../components/AppSheet.vue';
import SaveBar from '../components/SaveBar.vue';
import CheckBoxInput from '../components/form/CheckBoxInput.vue';
import FieldRow from '../components/form/FieldRow.vue';
import GeneralInput from '../components/form/GeneralInput.vue';
import SelectInput from '../components/form/SelectInput.vue';
import { INVALID_DATA_STATUS } from '../api/client.js';
import { usePlaylistsStore } from '../stores/playlists.js';
import { getApiErrorText, translateErrors } from '../errorTexts.js';

//Hours between automatic syncs; 0 stands for null, only by hand, because the select cannot hold null
const MANUAL_SYNC = 0;
const WEEK_HOURS = 168;
const SYNC_INTERVALS = [MANUAL_SYNC, 1, 6, 12, 24, WEEK_HOURS];
//Keeps the songs of a removed source: the default of the dialog
const KEEP = 'keep';
const REMOVED_SOURCES_FIELD = 'removed_sources.';

const props = defineProps({
    //null creates a playlist
    id: { type: Number, default: null }
});

const { t, te } = useI18n();
const router = useRouter();
const playlists = usePlaylistsStore();
const form = ref(null);
const name = ref('');
const isPublic = ref(false);
const syncInterval = ref(MANUAL_SYNC);
//{key, id, reference, sync_removals}, and the type of a saved one: key keeps each row its inputs when one above is removed; id null for a new source
const sources = ref([]);
//The sources the playlist was saved with: {id, type, reference}, to know which ones the editor took out
const originalSources = ref([]);
const isReady = ref(false);
const isSubmitting = ref(false);
const loadError = ref(null);
const errorMessage = ref(null);
//The dialog asking what happens to the songs of the sources taken out, and the answer of each: keep or remove
const isRemovalOpen = ref(false);
const removedSources = ref([]);
const removedChoices = ref({});
//The form as JSON when the playlist was loaded: the save bar lights up when the form differs from it
const loadedData = ref('');
let nextKey = 0;

//One the API has that the list does not, set some other way, still shows
const intervalOptions = computed(function () {
    const hours = [...SYNC_INTERVALS];
    if (!hours.includes(syncInterval.value)) {
        hours.push(syncInterval.value);
    }
    const options = [];
    for (const value of hours) {
        options.push({ value, label: getIntervalLabel(value) });
    }
    return options;
});

const backRoute = computed(function () {
    if (props.id === null) {
        return { name: 'playlists' };
    }
    return { name: 'playlist', params: { id: props.id } };
});

//Editing: the save bar is lit when the form differs from the playlist as it was loaded
const isChanged = computed(function () {
    return JSON.stringify(getFormData()) !== loadedData.value;
});

//A new playlist can always be saved
const isLit = computed(function () {
    if (props.id === null) {
        return true;
    }
    return isChanged.value;
});

const saveBarText = computed(function () {
    if (props.id === null) {
        return t('app.form.new');
    }
    if (isChanged.value) {
        return t('app.form.changed');
    }
    return t('app.form.unchanged');
});

watch(function () {
    return props.id;
}, load, { immediate: true });

async function load() {
    isReady.value = false;
    loadError.value = null;
    name.value = '';
    isPublic.value = false;
    syncInterval.value = MANUAL_SYNC;
    sources.value = [];
    originalSources.value = [];
    if (props.id === null) {
        addSource();
        isReady.value = true;
        return;
    }
    try {
        await playlists.loadPlaylist(props.id);
    } catch (error) {
        loadError.value = error;
        throw error;
    }
    const playlist = playlists.playlistsById[props.id];
    name.value = playlist.name;
    isPublic.value = playlist.public;
    syncInterval.value = playlist.sync_interval_hours ?? MANUAL_SYNC;
    for (const source of playlist.sources) {
        sources.value.push({
            key: nextKey++,
            id: source.id,
            type: source.type,
            reference: source.reference,
            sync_removals: source.sync_removals
        });
        originalSources.value.push({ id: source.id, type: source.type, reference: source.reference });
    }
    loadedData.value = JSON.stringify(getFormData());
    isReady.value = true;
}

//A new source has no type: the API finds its service from the reference
function addSource() {
    sources.value.push({ key: nextKey++, id: null, reference: '', sync_removals: true });
}

function removeSource(index) {
    sources.value.splice(index, 1);
}

function getTypeLabel(type) {
    const key = 'app.sourceTypes.' + type + '.label';
    return te(key) ? t(key) : type;
}

function getSourceLine(source) {
    return getTypeLabel(source.type) + ': ' + source.reference;
}

function getIntervalLabel(hours) {
    if (hours === MANUAL_SYNC) {
        return t('app.playlists.syncIntervals.manual');
    }
    if (hours === WEEK_HOURS) {
        return t('app.playlists.syncIntervals.weekly');
    }
    return t('app.playlists.syncIntervals.hours', hours);
}

//What the form holds now: the playlist and its sources, without the ones taken out
function getFormData() {
    const data = {
        name: name.value,
        public: isPublic.value,
        sync_interval_hours: syncInterval.value === MANUAL_SYNC ? null : syncInterval.value,
        sources: []
    };
    for (const source of sources.value) {
        data.sources.push({
            id: source.id,
            reference: source.reference,
            sync_removals: source.sync_removals
        });
    }
    return data;
}

//The sources the playlist had and the editor no longer shows
function getRemovedSources() {
    const kept = new Set();
    for (const source of sources.value) {
        kept.add(source.id);
    }
    const removed = [];
    for (const source of originalSources.value) {
        if (!kept.has(source.id)) {
            removed.push(source);
        }
    }
    return removed;
}

//Only called once the rules pass; the API checks the URLs and answers by field
async function submit() {
    errorMessage.value = null;
    const removed = getRemovedSources();
    if (removed.length === 0) {
        await save({});
        return;
    }
    //Asked before saving: what happens to the songs of each source taken out, keeping them by default
    removedSources.value = removed;
    const choices = {};
    for (const source of removed) {
        choices[source.id] = KEEP;
    }
    removedChoices.value = choices;
    isRemovalOpen.value = true;
}

async function confirmRemoval() {
    isRemovalOpen.value = false;
    await save(removedChoices.value);
}

//removed: source id -> 'keep' | 'remove' for the sources taken out
async function save(removed) {
    isSubmitting.value = true;
    errorMessage.value = null;
    const data = getFormData();
    data.removed_sources = removed;
    try {
        const playlist = await playlists.savePlaylist(props.id, data);
        router.push({ name: 'playlist', params: { id: playlist.id } });
    } catch (error) {
        if (error.statusCode !== INVALID_DATA_STATUS) {
            errorMessage.value = getApiErrorText(error);
            return;
        }
        const fields = Object.keys(error.errors);
        //The removed sources are not fields of the form: their error is shown above the buttons
        if (fields.some(isRemovedField)) {
            errorMessage.value = t('app.playlists.removedInvalid');
        }
        form.value.setErrors(translateErrors(error.errors, 'app.validation'));
    } finally {
        isSubmitting.value = false;
    }
}

function isRemovedField(field) {
    return field.startsWith(REMOVED_SOURCES_FIELD);
}

</script>
