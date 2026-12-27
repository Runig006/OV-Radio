<template>
    <section class="page playlist-edit-view container-xxl">
        <PageHeader :title="id === null ? t('app.playlists.new') : t('app.playlists.edit')" />
        <Form v-if="isReady" ref="form" class="form" @submit="submit">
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
                    <FieldRow label="app.playlists.cover" name="cover" wide>
                        <PictureInput
                            v-model="cover"
                            name="cover"
                            label="app.playlists.cover"
                            :image-url="coverUrl"
                        />
                    </FieldRow>
                </AppSheet>

                <SharedUsers
                    v-model="users"
                    class="users"
                    :locked-user-id="id === null ? auth.user.id : null"
                />

                <AppSheet
                    v-if="canAddSongs"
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
                                v-if="source.formIndex !== NO_FORM"
                                v-model="source.ref"
                                class="source-ref"
                                :definitions="forms[source.formIndex].fields"
                                :module-name="forms[source.formIndex].modules[0]"
                                group="refs"
                                :name-prefix="'source_' + source.key + '_'"
                            />
                            <span v-else class="lcd-tag dim source-ref">{{ refText(source.ref) }}</span>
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
                                    v-model="source.formIndex"
                                    :name="'sources.' + index + '.type'"
                                    label="crud.playlistEdit.type"
                                    :options="formOptionsFor(source)"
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
import SharedUsers from '../components/SharedUsers.vue';
import CheckBoxInput from '@doubledot/dmsc/components/form/inputs/checkBoxInput.vue';
import FieldRow from '../components/form/FieldRow.vue';
import PictureInput from '../components/form/PictureInput.vue';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import { getDownloadForms } from '../api/downloads.js';
import { applyPictureChange } from '../api/images.js';
import { syncPlaylist } from '../api/playlists.js';
import { buildFormOptions, findFormIndex, getSourceTypeLabel } from '../sourceForm.js';
import { useAuthStore } from '../stores/auth.js';
import { usePlaylistsStore } from '../stores/library.js';
import { useToastStore } from '../stores/toasts.js';
import { formatApiDateTime, refText } from '../utils.js';
import PageHeader from '../components/PageHeader.vue';

//Hours between automatic syncs; 0 stands for null, only by hand, because the select cannot hold null
const MANUAL_SYNC = 0;
const WEEK_HOURS = 168;
const SYNC_INTERVALS = [MANUAL_SYNC, 1, 6, 12, 24, WEEK_HOURS];

//The form of a saved source that no form of the loaded modules draws, as findFormIndex answers it
const NO_FORM = -1;

const props = defineProps({
    //null creates a playlist
    id: { type: Number, default: null }
});

const { t, locale } = useI18n();
const router = useRouter();
const auth = useAuthStore();
const playlists = usePlaylistsStore();
const toasts = useToastStore();
const form = ref(null);
const name = ref('');
const isPublic = ref(false);
//{key, id, type, module, formIndex, ref, sync_deletes, interval, options, synced_at, attempted_at, last_error}: key
//keeps each row its inputs when one above is removed; id null for a new source; type and module are the ones it was
//saved with, and formIndex the place in forms of the one that draws it
const sources = ref([]);
//Who it is shared with, {user_id, user_name, can_edit}, in the order they were added
const users = ref([]);
//The change of the cover, sent once the playlist is saved: null leaves it as it is
const cover = ref(null);
//The forms of the sources the downloaders take with the fields of their ref, from QUERY /downloads/forms
const forms = ref([]);
const isReady = ref(false);
const isSubmitting = ref(false);
const syncingSourceId = ref(null);
//The form as JSON when the playlist was loaded: the save bar lights up when the form differs from it
const loadedData = ref('');
let nextKey = 0;

//Without LIBRARY_ADD the sources are not shown nor sent: they bring new songs
const canAddSongs = computed(function () {
    return auth.can('library.add');
});

//The cover the playlist has; a new one has none
const coverUrl = computed(function () {
    if (props.id === null || playlists.byId[props.id] === undefined) {
        return null;
    }
    return playlists.byId[props.id].image;
});

const backRoute = computed(function () {
    if (props.id === null) {
        return { name: 'playlists' };
    }
    return { name: 'playlist', params: { id: props.id } };
});

//Editing: the save bar is lit when the form differs from the playlist as it was loaded
const isChanged = computed(function () {
    return JSON.stringify(getFormData()) !== loadedData.value || cover.value !== null;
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
    name.value = '';
    isPublic.value = false;
    sources.value = [];
    users.value = [];
    cover.value = null;
    try {
        forms.value = canAddSongs.value ? await getDownloadForms() : [];
        if (props.id === null) {
            //Who makes it edits it
            users.value = [{ user_id: auth.user.id, user_name: auth.user.name, can_edit: true }];
            loadedData.value = '';
            isReady.value = true;
            return;
        }
        await playlists.fetch([props.id]);
    } catch (error) {
        //The form stays hidden: the toast says what failed
        toasts.showError(error);
        return;
    }
    const playlist = playlists.byId[props.id];
    //Only its editors change it: the others go back to the playlist
    if (!playlist.can_edit) {
        router.replace({ name: 'playlist', params: { id: props.id } });
        return;
    }
    fill(playlist);
    isReady.value = true;
}

//The form from the playlist as the store has it
function fill(playlist) {
    name.value = playlist.name;
    isPublic.value = playlist.public;
    users.value = [];
    for (const user of playlist.users) {
        users.value.push({ user_id: user.user_id, user_name: user.user_name, can_edit: user.can_edit });
    }
    sources.value = [];
    for (const source of playlist.sources) {
        sources.value.push({
            key: nextKey++,
            id: source.id,
            type: source.type,
            module: source.module ?? null,
            formIndex: findFormIndex(forms.value, source),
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

//A new source starts with the first form there is
function addSource() {
    sources.value.push({
        key: nextKey++,
        id: null,
        type: null,
        module: null,
        formIndex: forms.value.length > 0 ? 0 : NO_FORM,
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

//The forms of the downloaders; a saved source that none of them draws keeps its type on the list
function formOptionsFor(source) {
    const options = buildFormOptions(forms.value);
    if (source.formIndex === NO_FORM && source.type !== null) {
        options.push({
            value: NO_FORM,
            label: getSourceTypeLabel(source.type)
        });
    }
    return options;
}

//The type of a source and the module whose form wrote its ref. A form of several modules keeps the one it was saved
//with
function readSourceForm(source) {
    if (source.formIndex === NO_FORM) {
        return {
            type: source.type,
            module: source.module
        };
    }
    const form = forms.value[source.formIndex];
    return {
        type: form.type,
        module: form.modules.includes(source.module) ? source.module : form.modules[0]
    };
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

function getIntervalLabel(hours) {
    if (hours === MANUAL_SYNC) {
        return t('app.playlists.syncIntervals.manual');
    }
    if (hours === WEEK_HOURS) {
        return t('app.playlists.syncIntervals.weekly');
    }
    return t('app.playlists.syncIntervals.hours', hours);
}

function dateText(value) {
    if (value === null || value === undefined) {
        return t('crud.playlistEdit.never');
    }
    return formatApiDateTime(value, locale.value);
}

//What the form holds now, to compare it with what was loaded
function getFormData() {
    const data = {
        name: name.value,
        public: isPublic.value,
        users: buildUsers(),
        sources: []
    };
    for (const source of sources.value) {
        data.sources.push({
            id: source.id,
            form: readSourceForm(source),
            ref: source.ref,
            sync_deletes: source.sync_deletes,
            interval: source.interval
        });
    }
    return data;
}

//The users in the shape of POST /playlists/save
function buildUsers() {
    const built = [];
    for (const user of users.value) {
        built.push({ user_id: user.user_id, can_edit: user.can_edit });
    }
    return built;
}

//The sources in the shape of POST /playlists/save; the backend has the modules check each new or changed ref
function buildSources() {
    const built = [];
    for (const source of sources.value) {
        const form = readSourceForm(source);
        const item = {
            type: form.type,
            module: form.module,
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
    try {
        const item = { name: name.value, public: isPublic.value, users: buildUsers() };
        if (canAddSongs.value) {
            item.sources = buildSources();
        }
        if (props.id !== null) {
            item.id = props.id;
        }
        const saved = await playlists.save([item]);
        await saveCover(saved[0].id);
        router.push({ name: 'playlist', params: { id: saved[0].id } });
    } catch (error) {
        toasts.showError(error);
    } finally {
        isSubmitting.value = false;
    }
}

//The cover goes once the playlist is saved; when it fails the playlist stays saved and the toast says why
async function saveCover(playlistId) {
    if (cover.value === null) {
        return;
    }
    try {
        await applyPictureChange('playlists', playlistId, cover.value);
        await playlists.fetch([playlistId]);
    } catch (error) {
        toasts.showError(error);
    }
}

//Queues the sync of one source of the saved playlist
async function syncSource(source) {
    syncingSourceId.value = source.id;
    try {
        const answer = await syncPlaylist(props.id, source.id);
        toasts.showSuccess(t('crud.playlist.queued', { count: answer.queued }, answer.queued));
    } catch (error) {
        toasts.showError(error);
    } finally {
        syncingSourceId.value = null;
    }
}
</script>
