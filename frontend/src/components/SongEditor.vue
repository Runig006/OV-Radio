<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('app.songEditor.title', { title: song.title })"
        class="song-editor-dialog"
        @update:model-value="setOpen"
    >
        <Form v-if="modelValue" ref="form" class="song-editor" @submit="save">
            <FieldRow label="app.songEditor.fields.title" name="title" wide>
                <GeneralInput
                    v-model="title"
                    name="title"
                    :aria-label="t('app.songEditor.fields.title')"
                    :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.title' }"
                    rules="required"
                />
            </FieldRow>
            <FieldRow label="app.songEditor.fields.artists" name="artists" wide>
                <SelectInput
                    v-model="artists"
                    name="artists"
                    multiple
                    taggable
                    allow-empty
                    :simple-value="false"
                    value-by="id"
                    text-by="name"
                    :options="searchArtists"
                    :aria-label="t('app.songEditor.fields.artists')"
                    :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.artists' }"
                    rules="required"
                />
            </FieldRow>
            <FieldRow label="app.songEditor.fields.album" name="album" wide>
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
            </FieldRow>
            <FieldRow label="app.songEditor.fields.track" name="track">
                <NumberInput
                    v-model="track"
                    name="track"
                    :min="1"
                    :max="999"
                    :aria-label="t('app.songEditor.fields.track')"
                    :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.track' }"
                />
            </FieldRow>
            <FieldRow label="app.songEditor.fields.disc" name="disc">
                <NumberInput
                    v-model="disc"
                    name="disc"
                    :min="1"
                    :max="99"
                    :aria-label="t('app.songEditor.fields.disc')"
                    :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.disc' }"
                />
            </FieldRow>
            <FieldRow label="app.songEditor.fields.year" name="year">
                <NumberInput
                    v-model="year"
                    name="year"
                    :min="1000"
                    :max="9999"
                    :aria-label="t('app.songEditor.fields.year')"
                    :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.year' }"
                />
            </FieldRow>
            <FieldRow label="app.songEditor.fields.genres" name="genres" wide>
                <SelectInput
                    v-model="genres"
                    name="genres"
                    multiple
                    taggable
                    :simple-value="false"
                    value-by="id"
                    text-by="name"
                    :options="searchGenres"
                    :aria-label="t('app.songEditor.fields.genres')"
                    :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.genres' }"
                />
            </FieldRow>
            <FieldRow label="app.songEditor.fields.variant" name="variant" wide>
                <SelectInput
                    v-model="variant"
                    name="variant"
                    :options="variantOptions"
                    :aria-label="t('app.songEditor.fields.variant')"
                    :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.variant' }"
                />
            </FieldRow>

            <p v-if="errorMessage !== null" class="notice">
                <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                <span>{{ errorMessage }}</span>
            </p>
            <SaveBar
                :text="barText"
                :is-lit="isChanged"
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
import FieldRow from './form/FieldRow.vue';
import GeneralInput from './form/GeneralInput.vue';
import NumberInput from './form/NumberInput.vue';
import SelectInput from './form/SelectInput.vue';
import { INVALID_DATA_STATUS } from '../api/client.js';
import { listEntities } from '../api/library.js';
import { updateSongs } from '../api/songs.js';
import { useAlbumsStore, useArtistsStore, useGenresStore, useSongsStore } from '../stores/entities.js';
import { sameArray } from '../utils.js';
import { getApiErrorText, translateErrorCode } from '../errorTexts.js';

//The variants in the order the select shows them; the original is 'original' here and null for the API
const VARIANTS = ['original', 'nightcore', 'daycore', 'sped_up', 'slowed'];
//The names of the fields in the keys of the API errors: songs.0.<field>
const FIELDS = ['title', 'artists', 'album', 'track', 'disc', 'year', 'genres', 'variant'];
//The section of the locale where the texts of the codes are
const ERROR_SECTION = 'app.songEditor.errors';

const props = defineProps({
    //Whether it is open: v-model
    modelValue: { type: Boolean, default: false },
    //The song as the songs store has it
    song: { type: Object, required: true }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const songs = useSongsStore();
const albumsStore = useAlbumsStore();
const artistsStore = useArtistsStore();
const genresStore = useGenresStore();
const form = ref(null);
const title = ref('');
const artists = ref([]);
const album = ref(null);
const track = ref('');
const disc = ref('');
const year = ref('');
const genres = ref([]);
const variant = ref('original');
const isSaving = ref(false);
const errorMessage = ref(null);

//The suggestions of each select: the rows of the library that match the text typed
const searchArtists = makeSearch('artists');
const searchAlbums = makeSearch('albums');
const searchGenres = makeSearch('genres');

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

//Whether the form differs from the song: the bar is lit then
const isChanged = computed(function () {
    return Object.keys(buildItem()).length > 1;
});

const barText = computed(function () {
    return isChanged.value ? t('app.form.changed') : t('app.form.unchanged');
});

//The form starts again from the song each time it opens
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        fill();
    }
});

function fill() {
    const song = props.song;
    title.value = song.title;
    artists.value = formRows(artistsStore.byId, song.artist_ids);
    const albumRows = formRows(albumsStore.byId, song.album_id === null ? [] : [song.album_id]);
    album.value = albumRows.length === 0 ? null : albumRows[0];
    track.value = numberToText(song.track);
    disc.value = numberToText(song.disc);
    year.value = numberToText(song.year);
    genres.value = formRows(genresStore.byId, song.genre_ids);
    variant.value = song.variant === null ? 'original' : song.variant;
    errorMessage.value = null;
}

//The song's id and only the fields that differ from the song as the store has it
function buildItem() {
    const song = props.song;
    const item = {
        id: song.id
    };
    if (title.value !== song.title) {
        item.title = title.value;
    }
    if (!sameArray(idsOf(artists.value), song.artist_ids)) {
        item.artists = referencesOf(artists.value);
    }
    const albumId = album.value === null ? null : album.value.id;
    if (albumId !== song.album_id) {
        item.album = album.value === null ? null : referenceOf(album.value);
    }
    const trackValue = textToNumber(track.value);
    if (trackValue !== song.track) {
        item.track = trackValue;
    }
    const discValue = textToNumber(disc.value);
    if (discValue !== song.disc) {
        item.disc = discValue;
    }
    const yearValue = textToNumber(year.value);
    if (yearValue !== song.year) {
        item.year = yearValue;
    }
    if (!sameArray(idsOf(genres.value), song.genre_ids)) {
        item.genres = referencesOf(genres.value);
    }
    const variantValue = variant.value === 'original' ? null : variant.value;
    if (variantValue !== song.variant) {
        item.variant = variantValue;
    }
    return item;
}

//Saves what changed; the row the API answers goes to the store and the dialog closes
async function save() {
    const item = buildItem();
    isSaving.value = true;
    errorMessage.value = null;
    try {
        const rows = await updateSongs([item]);
        songs.put(rows);
    } catch (error) {
        if (error.statusCode === INVALID_DATA_STATUS) {
            showErrors(error);
        } else {
            errorMessage.value = getApiErrorText(error);
        }
        return;
    } finally {
        isSaving.value = false;
    }
    setOpen(false);
}

//The codes of a field go under the field; the rest go under the form, and no code at all is shown as an error
function showErrors(error) {
    const fieldTexts = {};
    const messages = [];
    for (const [key, code] of Object.entries(error.errors)) {
        const field = key.split('.')[2];
        if (FIELDS.includes(field)) {
            fieldTexts[field] = translateErrorCode(code, ERROR_SECTION);
        } else {
            messages.push(translateErrorCode(code, ERROR_SECTION));
        }
    }
    form.value.setErrors(fieldTexts);
    if (messages.length > 0) {
        errorMessage.value = messages.join(' ');
    } else if (Object.keys(fieldTexts).length === 0) {
        errorMessage.value = getApiErrorText(error);
    }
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
