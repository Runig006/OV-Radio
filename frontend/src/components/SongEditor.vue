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
                    stepper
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
                    stepper
                    name="disc"
                    :min="1"
                    :max="99"
                    :aria-label="t('app.songEditor.fields.disc')"
                    :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.disc' }"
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
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import NumberInput from '@doubledot/dmsc/components/form/inputs/numberInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import { useAlbumsStore, useArtistsStore, useGenresStore, useSongsStore } from '../stores/library.js';
import { fold, sameArray } from '../utils.js';
import { getApiErrorText } from '../errorTexts.js';

//The variants in the order the select shows them; the original is 'original' here and null for the API
const VARIANTS = ['original', 'nightcore', 'daycore', 'sped_up', 'slowed'];
//Suggestions of a select at most
const MAX_SUGGESTIONS = 20;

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
const genres = ref([]);
const variant = ref('original');
const isSaving = ref(false);
const errorMessage = ref(null);

//The suggestions of each select: the rows of the library that match the text typed
const searchArtists = makeSearch(artistsStore);
const searchAlbums = makeSearch(albumsStore);
const searchGenres = makeSearch(genresStore);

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

const hasArtistsChanged = computed(function () {
    return !sameArray(idsOf(artists.value), props.song.artist_ids);
});

const hasGenresChanged = computed(function () {
    return !sameArray(idsOf(genres.value), props.song.genre_ids);
});

//The album, its track and its disc go together: they are the entry of the song on its album
const hasAlbumChanged = computed(function () {
    const albumId = album.value === null ? null : album.value.id;
    return albumId !== props.song.album_id || textToNumber(track.value) !== props.song.track || textToNumber(disc.value) !== props.song.disc;
});

//Whether the form differs from the song: the bar is lit then
const isChanged = computed(function () {
    const variantValue = variant.value === 'original' ? null : variant.value;
    return (
        title.value !== props.song.title ||
        hasArtistsChanged.value ||
        hasGenresChanged.value ||
        hasAlbumChanged.value ||
        variantValue !== props.song.variant
    );
});

const barText = computed(function () {
    return isChanged.value ? t('app.form.changed') : t('app.form.unchanged');
});

//The form starts again from the song each time it opens, with the library it suggests from
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        fill();
        Promise.all([artistsStore.ensureLoaded(), albumsStore.ensureLoaded(), genresStore.ensureLoaded()]).catch(function () {});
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
    genres.value = formRows(genresStore.byId, song.genre_ids);
    variant.value = song.variant === null ? 'original' : song.variant;
    errorMessage.value = null;
}

//The ids of the rows of a kind; the ones typed for a new row are created first, in order
async function resolveIds(store, rows, extra) {
    const ids = [];
    for (const row of rows) {
        if (typeof row.id === 'number') {
            ids.push(row.id);
        } else {
            const created = await store.save([{ name: row.name, ...extra }]);
            ids.push(created[0].id);
        }
    }
    return ids;
}

//The id's of the song and only the fields that differ from the song as the store has it
async function buildItem() {
    const song = props.song;
    const item = {
        id: song.id
    };
    if (title.value !== song.title) {
        item.title = title.value;
    }
    let artistIds = song.artist_ids;
    if (hasArtistsChanged.value) {
        artistIds = await resolveIds(artistsStore, artists.value, {});
        item.artists = artistIds.map(function (artistId, index) {
            return { artist_id: artistId, is_primary: index === 0 };
        });
    }
    if (hasGenresChanged.value) {
        item.genre_ids = await resolveIds(genresStore, genres.value, {});
    }
    if (hasAlbumChanged.value) {
        item.albums = await buildAlbums(artistIds);
    }
    const variantValue = variant.value === 'original' ? null : variant.value;
    if (variantValue !== song.variant) {
        item.variant = variantValue;
    }
    return item;
}

//The entries of the song on its albums: the others stay as they are, the edited one is the primary. A new album takes
//the first artist of the song
async function buildAlbums(artistIds) {
    const song = props.song;
    let albumId = null;
    if (album.value !== null) {
        if (typeof album.value.id === 'number') {
            albumId = album.value.id;
        } else {
            if (artistIds.length === 0) {
                throw new Error(t('crud.songEditor.albumNeedsArtist'));
            }
            const created = await albumsStore.save([{ name: album.value.name, artist_id: artistIds[0] }]);
            albumId = created[0].id;
        }
    }
    const entries = [];
    for (const entry of song.album_songs ?? []) {
        if (entry.album_id !== song.album_id && entry.album_id !== albumId) {
            entries.push({ album_id: entry.album_id, disc: entry.disc, track: entry.track, is_primary: false });
        }
    }
    if (albumId !== null) {
        entries.unshift({
            album_id: albumId,
            disc: textToNumber(disc.value),
            track: textToNumber(track.value),
            is_primary: true
        });
    }
    return entries;
}

//Saves what changed; the row the API answers goes to the store and the dialog closes
async function save() {
    isSaving.value = true;
    errorMessage.value = null;
    try {
        const item = await buildItem();
        await songs.save([item]);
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

function numberToText(value) {
    return value === null || value === undefined ? '' : String(value);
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
