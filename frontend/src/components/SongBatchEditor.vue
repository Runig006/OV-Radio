<template>
    <AppDialog
        :model-value="modelValue"
        :title="dialogTitle"
        class="song-batch-editor-dialog"
        @update:model-value="setOpen"
    >
        <Form v-if="modelValue" class="song-batch-editor" @submit="save">
            <p v-if="unavailableCount > 0" class="batch-note">{{ unavailableText }}</p>

            <div class="batch-fields">
                <section class="batch-field">
                    <div class="batch-head">
                        <span class="batch-name">{{ t('app.songEditor.fields.artists') }}</span>
                        <CheckBoxInput
                            v-model="apply.artists"
                            name="apply_artists"
                            switch
                            label="app.songBatchEditor.apply"
                        />
                    </div>
                    <div v-if="apply.artists" class="batch-body">
                        <KeysInput
                            v-model="artistsMode"
                            name="artists_mode"
                            :options="modeOptions"
                            :aria-label="t('app.songEditor.fields.artists')"
                        />
                        <SelectInput
                            v-model="artistsValue"
                            name="artists"
                            multiple
                            :taggable="artistsMode !== 'remove'"
                            :simple-value="false"
                            value-by="id"
                            text-by="name"
                            :options="searchArtists"
                            :aria-label="t('app.songEditor.fields.artists')"
                            :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.artists' }"
                        />
                    </div>
                </section>

                <section class="batch-field">
                    <div class="batch-head">
                        <span class="batch-name">{{ t('app.songEditor.fields.album') }}</span>
                        <CheckBoxInput
                            v-model="apply.album"
                            name="apply_album"
                            switch
                            label="app.songBatchEditor.apply"
                        />
                    </div>
                    <div v-if="apply.album" class="batch-body">
                        <p class="batch-hint">{{ t('app.songBatchEditor.albumHint') }}</p>
                        <SelectInput
                            v-model="album"
                            name="album"
                            taggable
                            allow-empty
                            :simple-value="false"
                            value-by="id"
                            text-by="name"
                            :options="searchAlbums"
                            :aria-label="t('app.songEditor.fields.album')"
                            :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.album' }"
                        />
                    </div>
                </section>

                <section class="batch-field">
                    <div class="batch-head">
                        <span class="batch-name">{{ t('app.songEditor.fields.genres') }}</span>
                        <CheckBoxInput
                            v-model="apply.genres"
                            name="apply_genres"
                            switch
                            label="app.songBatchEditor.apply"
                        />
                    </div>
                    <div v-if="apply.genres" class="batch-body">
                        <KeysInput
                            v-model="genresMode"
                            name="genres_mode"
                            :options="modeOptions"
                            :aria-label="t('app.songEditor.fields.genres')"
                        />
                        <SelectInput
                            v-model="genresValue"
                            name="genres"
                            multiple
                            :taggable="genresMode !== 'remove'"
                            :simple-value="false"
                            value-by="id"
                            text-by="name"
                            :options="searchGenres"
                            :aria-label="t('app.songEditor.fields.genres')"
                            :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.genres' }"
                        />
                    </div>
                </section>

                <section class="batch-field">
                    <div class="batch-head">
                        <span class="batch-name">{{ t('app.songEditor.fields.variant') }}</span>
                        <CheckBoxInput
                            v-model="apply.variant"
                            name="apply_variant"
                            switch
                            label="app.songBatchEditor.apply"
                        />
                    </div>
                    <div v-if="apply.variant" class="batch-body">
                        <SelectInput
                            v-model="variant"
                            name="variant"
                            :options="variantOptions"
                            :aria-label="t('app.songEditor.fields.variant')"
                            :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.variant' }"
                        />
                    </div>
                </section>
            </div>

            <p v-if="plan.noArtist.length > 0" class="notice">
                <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                <span>{{ noArtistText }}</span>
            </p>
            <p v-if="errorMessage !== null" class="notice">
                <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                <span>{{ errorMessage }}</span>
            </p>
            <div v-if="saveErrors.length > 0" class="batch-errors-box">
                <p class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                </p>
                <ul class="batch-errors">
                    <li v-for="(line, index) in saveErrors" :key="index">{{ line }}</li>
                </ul>
            </div>

            <SaveBar
                :text="summaryText"
                :is-lit="isLit"
                :is-saving="isSaving"
                :save-text="t('app.songEditor.save')"
                :cancel-text="t('app.songEditor.cancel')"
                @cancel="setOpen(false)"
            />
        </Form>
    </AppDialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { Form } from 'vee-validate';
import AppDialog from './AppDialog.vue';
import SaveBar from './SaveBar.vue';
import CheckBoxInput from '@doubledot/dmsc/components/form/inputs/checkBoxInput.vue';
import KeysInput from './form/KeysInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import { useAlbumsStore, useArtistsStore, useGenresStore, useSongsStore } from '../stores/library.js';
import { SONG_STATUS } from '../songStatus.js';
import { fold, sameArray } from '../utils.js';
import { getApiErrorText } from '../errorTexts.js';

//The variants in the order the select shows them; the original is 'original' here and null for the API
const VARIANTS = ['original', 'nightcore', 'daycore', 'sped_up', 'slowed'];
//What a chosen list does to the list of each song
const MODES = ['replace', 'add', 'remove'];
//Only these songs can be saved now
const EDITABLE_STATUSES = [SONG_STATUS.READY, SONG_STATUS.ALTERED];
//Suggestions of a select at most
const MAX_SUGGESTIONS = 20;
//How many titles the message about songs left without artist names before "y N más"
const LISTED_TITLES = 5;

const props = defineProps({
    //Whether it is open: v-model
    modelValue: {
        type: Boolean,
        default: false
    },
    //The ids of the selected songs, as the songs store has them
    songIds: {
        type: Array,
        default: function () {
            return [];
        }
    }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const songs = useSongsStore();
const albumsStore = useAlbumsStore();
const artistsStore = useArtistsStore();
const genresStore = useGenresStore();
const artistsMode = ref('replace');
const artistsValue = ref([]);
const album = ref(null);
const genresMode = ref('replace');
const genresValue = ref([]);
const variant = ref('original');
//Which fields are ticked: only a ticked field goes into the request
const apply = ref({
    artists: false,
    album: false,
    genres: false,
    variant: false
});
const isSaving = ref(false);
const errorMessage = ref(null);
//The lines of the songs that failed to save
const saveErrors = ref([]);

//The suggestions of each select: the rows of the library that match the text typed
const searchArtists = makeSearch(artistsStore);
const searchAlbums = makeSearch(albumsStore);
const searchGenres = makeSearch(genresStore);

//The modes of the lists, with their labels
const modeOptions = computed(function () {
    const options = [];
    for (const mode of MODES) {
        options.push({
            value: mode,
            label: t('app.songBatchEditor.modes.' + mode)
        });
    }
    return options;
});

//The variants with their labels, as SongEditor shows them
const variantOptions = computed(function () {
    const options = [];
    for (const key of VARIANTS) {
        options.push({
            value: key,
            label: t('app.songEditor.variants.' + key)
        });
    }
    return options;
});

//The selected songs that exist in the store and can be edited now
const editableRows = computed(function () {
    const rows = [];
    for (const id of props.songIds) {
        const row = songs.byId[id];
        if (row !== undefined && EDITABLE_STATUSES.includes(row.status)) {
            rows.push(row);
        }
    }
    return rows;
});

//How many of the selected songs cannot be edited now
const unavailableCount = computed(function () {
    return props.songIds.length - editableRows.value.length;
});

const unavailableText = computed(function () {
    const n = unavailableCount.value;
    return t('app.songBatchEditor.unavailable', { n: n }, n);
});

const dialogTitle = computed(function () {
    const n = props.songIds.length;
    return t('app.songBatchEditor.title', { n: n }, n);
});

//The request: one item per song that changes, with its id and only the ticked fields that change it; and the titles of
//the songs that would end with no artist
const plan = computed(function () {
    const items = [];
    const noArtist = [];
    for (const song of editableRows.value) {
        const item = {
            id: song.id
        };
        //Artists: the list the song ends with, checked against the one it has
        if (apply.value.artists) {
            const references = listTarget(song.artist_ids, artistsMode.value, artistsValue.value);
            if (listChanged(song.artist_ids, references)) {
                item.artists = references;
            }
            if (references.length === 0) {
                noArtist.push(song.title);
            }
        }
        //Album: null makes it a single
        if (apply.value.album) {
            const albumReference = album.value === null ? null : referenceOf(album.value);
            if (albumChanged(song.album_id, albumReference)) {
                item.album = albumReference;
            }
        }
        //Genres: the same modes as the artists, and an empty list is fine
        if (apply.value.genres) {
            const references = listTarget(song.genre_ids, genresMode.value, genresValue.value);
            if (listChanged(song.genre_ids, references)) {
                item.genres = references;
            }
        }
        //Variant: a field with nothing picked is not sent
        if (apply.value.variant && variant.value !== null) {
            const variantValue = variant.value === 'original' ? null : variant.value;
            if (variantValue !== song.variant) {
                item.variant = variantValue;
            }
        }
        if (Object.keys(item).length > 1) {
            items.push(item);
        }
    }
    return {
        items: items,
        noArtist: noArtist
    };
});

//Saving needs something to change and no song left without artist
const isLit = computed(function () {
    return plan.value.items.length > 0 && plan.value.noArtist.length === 0;
});

const summaryText = computed(function () {
    const n = plan.value.items.length;
    return t('app.songBatchEditor.summary', { n: n }, n);
});

//The first titles of the songs left without artist, then how many more
const noArtistText = computed(function () {
    const titles = plan.value.noArtist;
    const listed = titles.slice(0, LISTED_TITLES);
    let text = listed.join(', ');
    const extra = titles.length - listed.length;
    if (extra > 0) {
        text += ' ' + t('app.songBatchEditor.andMore', { n: extra }, extra);
    }
    return t('app.songBatchEditor.noArtist', { songs: text });
});

//The form starts again from the songs each time it opens
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        fill();
        Promise.all([artistsStore.ensureLoaded(), albumsStore.ensureLoaded(), genresStore.ensureLoaded()]).catch(function () {});
    }
}, { immediate: true });

//Every field starts unticked; a value the editable songs share is shown, otherwise the field starts empty
function fill() {
    const rows = editableRows.value;
    apply.value = {
        artists: false,
        album: false,
        genres: false,
        variant: false
    };
    artistsMode.value = 'replace';
    genresMode.value = 'replace';
    errorMessage.value = null;
    saveErrors.value = [];
    if (rows.length === 0) {
        artistsValue.value = [];
        album.value = null;
        genresValue.value = [];
        variant.value = 'original';
        return;
    }
    const first = rows[0];
    const artistIds = allSame(rows, 'artist_ids') ? first.artist_ids : [];
    artistsValue.value = formRows(artistsStore.byId, artistIds);
    const albumId = allSame(rows, 'album_id') ? first.album_id : null;
    const albumRows = formRows(albumsStore.byId, albumId === null ? [] : [albumId]);
    album.value = albumRows.length === 0 ? null : albumRows[0];
    const genreIds = allSame(rows, 'genre_ids') ? first.genre_ids : [];
    genresValue.value = formRows(genresStore.byId, genreIds);
    if (allSame(rows, 'variant')) {
        variant.value = first.variant === null ? 'original' : first.variant;
    } else {
        variant.value = null;
    }
}

//Whether every row has the same value of a field; lists are compared in order
function allSame(rows, key) {
    for (const row of rows) {
        if (!sameValue(row[key], rows[0][key])) {
            return false;
        }
    }
    return true;
}

function sameValue(a, b) {
    if (Array.isArray(a)) {
        return sameArray(a, b);
    }
    return a === b;
}

//The list a song ends with for one list field: replace takes the chosen ones, add appends the new ones, remove drops them
function listTarget(currentIds, mode, rows) {
    if (mode === 'replace') {
        return referencesOf(rows);
    }
    const references = [];
    if (mode === 'add') {
        for (const id of currentIds) {
            references.push({ id: id });
        }
        for (const row of rows) {
            if (typeof row.id !== 'number' || !currentIds.includes(row.id)) {
                references.push(referenceOf(row));
            }
        }
        return references;
    }
    for (const id of currentIds) {
        if (!containsId(rows, id)) {
            references.push({ id: id });
        }
    }
    return references;
}

//Whether a list changes: a typed name always does, otherwise the ids in order are compared
function listChanged(currentIds, references) {
    const ids = [];
    for (const reference of references) {
        if (typeof reference.id !== 'number') {
            return true;
        }
        ids.push(reference.id);
    }
    return !sameArray(ids, currentIds);
}

//Whether the album changes: a typed name always does; null is the single
function albumChanged(currentId, reference) {
    if (reference === null) {
        return currentId !== null;
    }
    if (typeof reference.id !== 'number') {
        return true;
    }
    return reference.id !== currentId;
}

function containsId(rows, id) {
    for (const row of rows) {
        if (row.id === id) {
            return true;
        }
    }
    return false;
}

//The ids of the references of a list: the ones typed for a new row are created first, once for each name
async function resolveIds(store, references, created) {
    const ids = [];
    for (const reference of references) {
        if (typeof reference.id === 'number') {
            ids.push(reference.id);
            continue;
        }
        const name = store.$id + ':' + reference.name;
        if (created[name] === undefined) {
            const saved = await store.save([{ name: reference.name }]);
            created[name] = saved[0].id;
        }
        ids.push(created[name]);
    }
    return ids;
}

//The item of the plan in the shape of POST /songs/save, with the typed names already created
async function toSaveItem(item, created) {
    const song = songs.byId[item.id];
    const saveItem = { id: item.id };
    let artistIds = song.artist_ids;
    if (item.artists !== undefined) {
        artistIds = await resolveIds(artistsStore, item.artists, created);
        saveItem.artists = artistIds.map(function (artistId, index) {
            return { artist_id: artistId, is_primary: index === 0 };
        });
    }
    if (item.genres !== undefined) {
        saveItem.genre_ids = await resolveIds(genresStore, item.genres, created);
    }
    if (item.album !== undefined) {
        saveItem.albums = await buildAlbums(song, item.album, artistIds, created);
    }
    if (item.variant !== undefined) {
        saveItem.variant = item.variant;
    }
    return saveItem;
}

//The entries of the song on its albums: the others stay, the chosen one is the primary, null is a single. A new album
//takes the first artist of the song
async function buildAlbums(song, reference, artistIds, created) {
    let albumId = null;
    if (reference !== null) {
        if (typeof reference.id === 'number') {
            albumId = reference.id;
        } else {
            const name = 'albums:' + reference.name + ':' + artistIds[0];
            if (artistIds.length === 0) {
                throw new Error(t('crud.songEditor.albumNeedsArtist'));
            }
            if (created[name] === undefined) {
                const saved = await albumsStore.save([{ name: reference.name, artist_id: artistIds[0] }]);
                created[name] = saved[0].id;
            }
            albumId = created[name];
        }
    }
    const entries = [];
    for (const entry of song.album_songs ?? []) {
        if (entry.album_id !== song.album_id && entry.album_id !== albumId) {
            entries.push({ album_id: entry.album_id, disc: entry.disc, track: entry.track, is_primary: false });
        }
    }
    if (albumId !== null) {
        entries.unshift({ album_id: albumId, disc: null, track: null, is_primary: true });
    }
    return entries;
}

//Saves the items; the rows the API answers go to the store and the dialog closes
async function save() {
    if (!isLit.value || isSaving.value) {
        return;
    }
    const items = plan.value.items;
    isSaving.value = true;
    errorMessage.value = null;
    saveErrors.value = [];
    try {
        const created = {};
        const saveItems = [];
        for (const item of items) {
            saveItems.push(await toSaveItem(item, created));
        }
        await songs.save(saveItems);
    } catch (error) {
        errorMessage.value = error.statusCode === undefined ? error.message : getApiErrorText(error);
        return;
    } finally {
        isSaving.value = false;
    }
    setOpen(false);
}

function setOpen(isOpen) {
    emit('update:modelValue', isOpen);
}

//A search of one kind of the library, on the rows loaded: the rows that match, as {id, name}
function makeSearch(store) {
    return async function (query) {
        const wanted = fold(query ?? '');
        const options = [];
        for (const row of store.rows) {
            if (fold(row.name).includes(wanted)) {
                options.push({ id: row.id, name: row.name });
                if (options.length >= MAX_SUGGESTIONS) {
                    break;
                }
            }
        }
        return options;
    };
}

//The form's rows of some ids, in their order; an id the store does not have yet is kept as its id alone, so a save never drops it
function formRows(byId, ids) {
    const rows = [];
    for (const id of ids) {
        const row = byId[id];
        if (row === undefined) {
            rows.push({
                id: id,
                name: ''
            });
        } else {
            rows.push(row);
        }
    }
    return rows;
}

function idsOf(rows) {
    const ids = [];
    for (const row of rows) {
        ids.push(row.id);
    }
    return ids;
}

function referencesOf(rows) {
    const references = [];
    for (const row of rows) {
        references.push(referenceOf(row));
    }
    return references;
}

//The id of a row the API has; a row typed for a new one has only its name
function referenceOf(row) {
    if (typeof row.id === 'number') {
        return { id: row.id };
    }
    return { name: row.name };
}

</script>
