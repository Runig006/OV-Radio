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
                            <ModuleSettingsForm
                                v-if="findType(source) !== null"
                                v-model="source.ref"
                                class="source-ref"
                                :definitions="findType(source).fields"
                                :module-name="findType(source).module"
                                group="refs"
                                :name-prefix="'source_' + source.key + '_'"
                            />
                            <span v-else class="lcd-tag dim source-ref">{{ Object.values(source.ref).join(' ') }}</span>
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
                                <SelectInput
                                    v-model="source.type"
                                    :name="'sources.' + index + '.type'"
                                    label="crud.playlistEdit.type"
                                    :options="typeOptionsFor(source)"
                                />
                                <SelectInput
                                    v-model="source.interval"
                                    :name="'sources.' + index + '.sync_interval_hours'"
                                    label="app.playlists.syncInterval"
                                    :options="intervalOptionsFor(source)"
                                />
                                <div class="sync">
                                    <span class="sync-name">{{ t('app.playlists.syncRemovals') }}</span>
                                    <p class="sync-hint">{{ t('app.playlists.syncRemovalsHint') }}</p>
                                </div>
                                <CheckBoxInput
                                    v-model="source.sync_deletes"
                                    :name="'sources.' + index + '.sync_deletes'"
                                    switch
                                    :aria-label="t('app.playlists.syncRemovals')"
                                />
                            </div>
                            <div v-if="source.id !== null" class="options">
                                <span class="lcd-tag dim">
                                    {{ t('crud.playlistEdit.syncedAt', { date: dateText(source.synced_at) }) }}
                                </span>
                                <span class="lcd-tag dim">
                                    {{ t('crud.playlistEdit.attemptedAt', { date: dateText(source.attempted_at) }) }}
                                </span>
                                <span v-if="source.last_error" class="lcd-tag bad">{{ source.last_error }}</span>
                                <button
                                    v-if="id !== null"
                                    type="button"
                                    class="btn btn-secondary"
                                    :disabled="syncingSourceId === source.id"
                                    @click="syncSource(source)"
                                >
                                    <i class="fa-solid fa-rotate"></i> {{ t('app.playlists.sync') }}
                                </button>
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

            <p v-if="syncMessage !== null" class="notice">
                <span class="lcd-tag">{{ t('app.form.done') }}</span>
                <span>{{ syncMessage }}</span>
            </p>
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
    </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import { Form } from 'vee-validate';
import AppSheet from '../components/AppSheet.vue';
import ModuleSettingsForm from '../components/ModuleSettingsForm.vue';
import SaveBar from '../components/SaveBar.vue';
import CheckBoxInput from '@doubledot/dmsc/components/form/inputs/checkBoxInput.vue';
import FieldRow from '../components/form/FieldRow.vue';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import { getDownloadTypes } from '../api/downloads.js';
import { syncPlaylist } from '../api/playlists.js';
import { useAuthStore } from '../stores/auth.js';
import { usePlaylistsStore } from '../stores/library.js';
import { getApiErrorText } from '../errorTexts.js';

//Hours between automatic syncs; 0 stands for null, only by hand, because the select cannot hold null
const MANUAL_SYNC = 0;
const WEEK_HOURS = 168;
const SYNC_INTERVALS = [MANUAL_SYNC, 1, 6, 12, 24, WEEK_HOURS];

const props = defineProps({
    //null creates a playlist
    id: { type: Number, default: null }
});

const { t, te, locale } = useI18n();
const router = useRouter();
const auth = useAuthStore();
const playlists = usePlaylistsStore();
const form = ref(null);
const name = ref('');
const isPublic = ref(false);
//{key, id, type, ref, sync_deletes, interval, options, synced_at, attempted_at, last_error}: key keeps each
//row its inputs when one above is removed; id null for a new source
const sources = ref([]);
//The types of source the enabled downloaders handle with the fields of their ref, from QUERY /downloads/types
const types = ref([]);
const isReady = ref(false);
const isSubmitting = ref(false);
const loadError = ref(null);
const errorMessage = ref(null);
const syncMessage = ref(null);
const syncingSourceId = ref(null);
//The form as JSON when the playlist was loaded: the save bar lights up when the form differs from it
const loadedData = ref('');
let nextKey = 0;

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
    syncMessage.value = null;
    name.value = '';
    isPublic.value = false;
    sources.value = [];
    try {
        const loaded = await getDownloadTypes();
        const sourceTypes = [];
        for (const item of loaded) {
            //A single download has nothing to sync
            if (item.is_single !== true) {
                sourceTypes.push(item);
            }
        }
        types.value = sourceTypes;
        if (props.id === null) {
            loadedData.value = '';
            isReady.value = true;
            return;
        }
        await playlists.fetch([props.id]);
    } catch (error) {
        loadError.value = error;
        return;
    }
    fill(playlists.byId[props.id]);
    isReady.value = true;
}

//The form from the playlist as the store has it
function fill(playlist) {
    name.value = playlist.name;
    isPublic.value = playlist.public;
    sources.value = [];
    for (const source of playlist.sources) {
        sources.value.push({
            key: nextKey++,
            id: source.id,
            type: source.type,
            ref: source.ref,
            sync_deletes: source.sync_deletes,
            interval: source.sync_interval_hours ?? MANUAL_SYNC,
            options: source.options,
            synced_at: source.synced_at,
            attempted_at: source.attempted_at,
            last_error: source.last_error
        });
    }
    loadedData.value = JSON.stringify(getFormData());
}

//A new source starts with the first type there is
function addSource() {
    sources.value.push({
        key: nextKey++,
        id: null,
        type: types.value.length > 0 ? types.value[0].type : null,
        ref: {},
        sync_deletes: false,
        interval: MANUAL_SYNC,
        options: {},
        synced_at: null,
        attempted_at: null,
        last_error: null
    });
}

function removeSource(index) {
    sources.value.splice(index, 1);
}

//The type of a source with its module and the fields of its ref; null when no loaded module downloads it
function findType(source) {
    for (const item of types.value) {
        if (item.type === source.type) {
            return item;
        }
    }
    return null;
}

//The types of the downloaders; the type of a saved source stays on the list even when its module is off
function typeOptionsFor(source) {
    const options = [];
    let hasOwn = false;
    for (const item of types.value) {
        options.push({ value: item.type, label: getTypeLabel(item.type) });
        if (item.type === source.type) {
            hasOwn = true;
        }
    }
    if (!hasOwn && source.type !== null) {
        options.push({ value: source.type, label: getTypeLabel(source.type) });
    }
    return options;
}

//The intervals of the list, and the one of the source when it is some other
function intervalOptionsFor(source) {
    const hours = [...SYNC_INTERVALS];
    if (!hours.includes(source.interval)) {
        hours.push(source.interval);
    }
    const options = [];
    for (const value of hours) {
        options.push({ value, label: getIntervalLabel(value) });
    }
    return options;
}

function getTypeLabel(type) {
    //The type is a domain, so it goes in brackets
    const key = "app.sourceTypes['" + type + "'].label";
    return te(key) ? t(key) : type;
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

//The API sends UTC without a zone mark: without it the browser would read it as local time
function dateText(value) {
    if (value === null || value === undefined) {
        return t('crud.playlistEdit.never');
    }
    const zoned = /(Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z';
    return new Date(zoned).toLocaleString(locale.value);
}

//What the form holds now, to compare it with what was loaded
function getFormData() {
    const data = {
        name: name.value,
        public: isPublic.value,
        sources: []
    };
    for (const source of sources.value) {
        data.sources.push({
            id: source.id,
            type: source.type,
            ref: source.ref,
            sync_deletes: source.sync_deletes,
            interval: source.interval
        });
    }
    return data;
}

//The sources in the shape of POST /playlists/save; the backend has the module check each new or changed ref
function buildSources() {
    const built = [];
    for (const source of sources.value) {
        const item = {
            type: source.type,
            ref: source.ref,
            options: source.options,
            sync_deletes: source.sync_deletes,
            sync_interval_hours: source.interval === MANUAL_SYNC ? null : source.interval
        };
        if (source.id !== null) {
            item.id = source.id;
        }
        built.push(item);
    }
    return built;
}

//Only called once the rules pass
async function submit() {
    isSubmitting.value = true;
    errorMessage.value = null;
    try {
        const item = { name: name.value, public: isPublic.value, sources: buildSources() };
        if (props.id === null) {
            item.user_id = auth.user.id;
        } else {
            item.id = props.id;
        }
        const saved = await playlists.save([item]);
        router.push({ name: 'playlist', params: { id: saved[0].id } });
    } catch (error) {
        errorMessage.value = error.statusCode === undefined ? error.message : getApiErrorText(error);
    } finally {
        isSubmitting.value = false;
    }
}

//Queues the sync of one source of the saved playlist
async function syncSource(source) {
    syncingSourceId.value = source.id;
    syncMessage.value = null;
    errorMessage.value = null;
    try {
        const answer = await syncPlaylist(props.id, source.id);
        syncMessage.value = t('crud.playlist.queued', { count: answer.queued }, answer.queued);
    } catch (error) {
        errorMessage.value = getApiErrorText(error);
    } finally {
        syncingSourceId.value = null;
    }
}
</script>
