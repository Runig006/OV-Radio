<template>
    <section class="page playlist-edit-view container-xxl">
        <div class="header">
            <h1 class="title">{{ id === null ? t('app.playlists.new') : t('app.playlists.edit') }}</h1>
        </div>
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

                <AppSheet
                    class="users"
                    :title="t('app.playlists.users')"
                    icon="person"
                    :note="t('app.playlists.userTotal', { total: users.length }, users.length)"
                    :intro="t('app.playlists.usersHint')"
                >
                    <ul class="user-list">
                        <li v-for="(user, index) in users" :key="user.user_id" class="user">
                            <span class="user-name">{{ getUserLabel(user) }}</span>
                            <span v-if="isLockedEditor(user)" class="lcd-tag">{{ t('app.playlists.canEdit') }}</span>
                            <div v-else class="user-edit">
                                <span class="sync-name">{{ t('app.playlists.canEdit') }}</span>
                                <CheckBoxInput
                                    v-model="user.can_edit"
                                    :name="'users.' + index + '.can_edit'"
                                    switch
                                    :aria-label="t('app.playlists.canEdit')"
                                />
                            </div>
                            <button
                                v-if="user.user_id !== auth.user.id"
                                type="button"
                                class="btn btn-danger btn-icon"
                                :title="t('app.playlists.removeUser')"
                                :aria-label="t('app.playlists.removeUser')"
                                @click="removeUser(index)"
                            >
                                <i class="fa-solid fa-trash" aria-hidden="true"></i>
                            </button>
                        </li>
                    </ul>
                    <div class="body">
                        <FieldRow label="app.playlists.addUser" name="add_user" wide>
                            <SelectInput
                                v-model="pickedUser"
                                name="add_user"
                                allow-empty
                                :simple-value="false"
                                value-by="id"
                                text-by="name"
                                :options="searchUsers"
                                :aria-label="t('app.playlists.addUser')"
                            />
                        </FieldRow>
                    </div>
                </AppSheet>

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
import PictureInput from '../components/form/PictureInput.vue';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import { getDownloadTypes } from '../api/downloads.js';
import { applyPictureChange } from '../api/images.js';
import { searchUserNames, syncPlaylist } from '../api/playlists.js';
import { useAuthStore } from '../stores/auth.js';
import { usePlaylistsStore } from '../stores/library.js';
import { useToastStore } from '../stores/toasts.js';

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
const toasts = useToastStore();
const form = ref(null);
const name = ref('');
const isPublic = ref(false);
//{key, id, type, ref, sync_deletes, interval, options, synced_at, attempted_at, last_error}: key keeps each
//row its inputs when one above is removed; id null for a new source
const sources = ref([]);
//Who it is shared with, {user_id, user_name, can_edit}, in the order they were added
const users = ref([]);
//The user just picked in the search, before it joins the list
const pickedUser = ref(null);
//The change of the cover, sent once the playlist is saved: null leaves it as it is
const cover = ref(null);
//The types of source the enabled downloaders handle with the fields of their ref, from QUERY /downloads/types
const types = ref([]);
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

//A user picked in the search joins the list, to read it until the switch says otherwise
watch(pickedUser, function (picked) {
    if (picked === null || picked === undefined) {
        return;
    }
    if (!hasUser(picked.id)) {
        users.value.push({ user_id: picked.id, user_name: picked.name, can_edit: false });
    }
    pickedUser.value = null;
});

async function load() {
    isReady.value = false;
    name.value = '';
    isPublic.value = false;
    sources.value = [];
    users.value = [];
    cover.value = null;
    try {
        types.value = canAddSongs.value ? await loadSourceTypes() : [];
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

//The types of source the enabled downloaders handle; a single download has nothing to sync
async function loadSourceTypes() {
    const loaded = await getDownloadTypes();
    const sourceTypes = [];
    for (const item of loaded) {
        if (item.is_single !== true) {
            sourceTypes.push(item);
        }
    }
    return sourceTypes;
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

function removeUser(index) {
    users.value.splice(index, 1);
}

function hasUser(userId) {
    for (const user of users.value) {
        if (user.user_id === userId) {
            return true;
        }
    }
    return false;
}

//The users whose name has the text, without the ones already in the list
async function searchUsers(query) {
    const found = await searchUserNames(query ?? '');
    const options = [];
    for (const row of found) {
        if (!hasUser(row.id)) {
            options.push({ id: row.id, name: row.name });
        }
    }
    return options;
}

function getUserLabel(user) {
    if (user.user_id === auth.user.id) {
        return t('app.playlists.you', { name: user.user_name });
    }
    return user.user_name;
}

//Who makes a playlist edits it, whatever the switch would say
function isLockedEditor(user) {
    return props.id === null && user.user_id === auth.user.id;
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
        users: buildUsers(),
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

//The users in the shape of POST /playlists/save
function buildUsers() {
    const built = [];
    for (const user of users.value) {
        built.push({ user_id: user.user_id, can_edit: user.can_edit });
    }
    return built;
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
