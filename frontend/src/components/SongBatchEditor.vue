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
                        <span class="batch-name">{{ t('app.songEditor.fields.year') }}</span>
                        <CheckBoxInput
                            v-model="apply.year"
                            name="apply_year"
                            switch
                            label="app.songBatchEditor.apply"
                        />
                    </div>
                    <div v-if="apply.year" class="batch-body">
                        <NumberInput
                            v-model="year"
                            name="year"
                            :min="1000"
                            :max="9999"
                            :aria-label="t('app.songEditor.fields.year')"
                            :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.year' }"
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
import CheckBoxInput from './form/CheckBoxInput.vue';
import KeysInput from './form/KeysInput.vue';
import NumberInput from './form/NumberInput.vue';
import SelectInput from './form/SelectInput.vue';
import { INVALID_DATA_STATUS } from '../api/client.js';
import { listEntities } from '../api/library.js';
import { updateSongs } from '../api/songs.js';
import { useAlbumsStore, useArtistsStore, useGenresStore, useSongsStore } from '../stores/entities.js';
import { SONG_STATUS } from '../songStatus.js';
import { sameArray } from '../utils.js';
import { getApiErrorText, translateErrorCode } from '../errorTexts.js';

//The variants in the order the select shows them; the original is 'original' here and null for the API
const VARIANTS = ['original', 'nightcore', 'daycore', 'sped_up', 'slowed'];
//What a chosen list does to the list of each song
const MODES = ['replace', 'add', 'remove'];
//Only these songs can be saved now
const EDITABLE_STATUSES = [SONG_STATUS.READY, SONG_STATUS.ALTERED];
//How many titles the message about songs left without artist names before "y N más"
const LISTED_TITLES = 5;
//The section of the locale where the texts of the codes are
const ERROR_SECTION = 'app.songEditor.errors';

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

const { t, te } = useI18n();
const songs = useSongsStore();
const albumsStore = useAlbumsStore();
const artistsStore = useArtistsStore();
const genresStore = useGenresStore();
const artistsMode = ref('replace');
const artistsValue = ref([]);
const album = ref(null);
const year = ref('');
const genresMode = ref('replace');
const genresValue = ref([]);
const variant = ref('original');
//Which fields are ticked: only a ticked field goes into the request
const apply = ref({
    artists: false,
    album: false,
    year: false,
    genres: false,
    variant: false
});
const isSaving = ref(false);
const errorMessage = ref(null);
//The lines of a 422: one per song and field
const saveErrors = ref([]);

//The suggestions of each select: the rows of the library that match the text typed
const searchArtists = makeSearch('artists');
const searchAlbums = makeSearch('albums');
const searchGenres = makeSearch('genres');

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
        //Year: an empty field clears it
        if (apply.value.year) {
            const yearValue = textToNumber(year.value);
            if (yearValue !== song.year) {
                item.year = yearValue;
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
    }
}, { immediate: true });

//Every field starts unticked; a value the editable songs share is shown, otherwise the field starts empty
function fill() {
    const rows = editableRows.value;
    apply.value = {
        artists: false,
        album: false,
        year: false,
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
        year.value = '';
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
    year.value = allSame(rows, 'year') ? numberToText(first.year) : '';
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
        const rows = await updateSongs(items);
        songs.put(rows);
    } catch (error) {
        if (error.statusCode === INVALID_DATA_STATUS) {
            showErrors(error, items);
        } else {
            errorMessage.value = getApiErrorText(error);
        }
        return;
    } finally {
        isSaving.value = false;
    }
    setOpen(false);
}

//Each code of the API is one line: the song, the field and the text; a code with no line is shown as the error
function showErrors(error, items) {
    const lines = [];
    for (const [key, code] of Object.entries(error.errors)) {
        //The key is songs.<i>.<field>, where <i> is the place of the item in the request
        const parts = key.split('.');
        const sent = items[Number(parts[1])];
        const title = sent === undefined ? '' : titleOfId(sent.id);
        lines.push(title + ' — ' + fieldLabel(parts[2]) + ': ' + translateErrorCode(code, ERROR_SECTION));
    }
    saveErrors.value = lines;
    if (lines.length === 0) {
        errorMessage.value = getApiErrorText(error);
    }
}

//The title of a song as the store has it; the id when the store does not
function titleOfId(id) {
    const row = songs.byId[id];
    if (row === undefined) {
        return String(id);
    }
    return row.title;
}

//The text of a field of the API's error keys; the name itself when there is no text
function fieldLabel(field) {
    if (field === undefined) {
        return '';
    }
    const key = 'app.songEditor.fields.' + field;
    return te(key) ? t(key) : field;
}

function setOpen(isOpen) {
    emit('update:modelValue', isOpen);
}

//A search of one kind of the library: the rows that match, as {id, name}
function makeSearch(kind) {
    return async function (query) {
        const answer = await listEntities(kind, {
            search: query,
            limit: 20
        });
        const options = [];
        for (const row of answer.data) {
            options.push({
                id: row.id,
                name: row.name
            });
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

function numberToText(value) {
    return value === null ? '' : String(value);
}

//An empty field is null; a text that is not a number goes as it is, so the API answers it
function textToNumber(text) {
    if (text === '' || text === null) {
        return null;
    }
    const number = Number(text);
    return Number.isNaN(number) ? text : number;
}
</script>
