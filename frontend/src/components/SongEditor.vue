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
            <FieldRow label="groups.fields.aliases" hint="app.songEditor.fields.aliasesHint" name="aliases" wide>
                <SelectInput
                    v-model="aliases"
                    name="aliases"
                    multiple
                    taggable
                    value-by="value"
                    text-by="label"
                    :options="aliasOptions"
                    :aria-label="t('groups.fields.aliases')"
                    :custom-validation-texts="{ fieldLabel: 'groups.fields.aliases' }"
                />
            </FieldRow>
            <FieldRow label="app.songEditor.fields.artists" name="artists" wide>
                <SelectInput
                    v-model="artists"
                    name="artists"
                    multiple
                    allow-empty
                    :simple-value="false"
                    value-by="id"
                    text-by="name"
                    :options="searchArtists"
                    :aria-label="t('app.songEditor.fields.artists')"
                    :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.artists' }"
                />
            </FieldRow>
            <FieldRow label="app.songEditor.fields.album" name="album" wide>
                <SelectInput
                    v-model="album"
                    name="album"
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
            <FieldRow label="app.songEditor.fields.infoStatus" name="infoStatus" wide>
                <SelectInput
                    v-model="infoStatus"
                    name="infoStatus"
                    :options="infoStatusOptions"
                    :aria-label="t('app.songEditor.fields.infoStatus')"
                    :custom-validation-texts="{ fieldLabel: 'app.songEditor.fields.infoStatus' }"
                />
            </FieldRow>
            <FieldRow label="app.songEditor.fields.blockMeta" hint="app.songEditor.fields.blockMetaHint" name="blockMeta" wide>
                <CheckBoxInput
                    v-model="blockMeta"
                    name="blockMeta"
                    switch
                    :aria-label="t('app.songEditor.fields.blockMeta')"
                />
            </FieldRow>

            <FieldRow label="app.songEditor.fields.cover" hint="app.songEditor.fields.coverHint" name="cover" wide>
                <PictureInput
                    v-model="cover"
                    name="cover"
                    label="app.songEditor.fields.cover"
                    :image-url="song.cover"
                    :fallback-url="albumCover"
                    fallback-tag="app.songEditor.fields.coverFromAlbum"
                    fit="contain"
                />
            </FieldRow>

            <ExternalIdsEditor
                v-model="externalIds"
                entity="songs"
                label="app.songEditor.fields.externalIds"
            />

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
import CheckBoxInput from '@doubledot/dmsc/components/form/inputs/checkBoxInput.vue';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import NumberInput from '@doubledot/dmsc/components/form/inputs/numberInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import ExternalIdsEditor from './ExternalIdsEditor.vue';
import PictureInput from './form/PictureInput.vue';
import { applyPictureChange } from '../api/images.js';
import { getAlbumCover, useAlbumsStore, useArtistsStore, useGenresStore, useSongsStore } from '../stores/library.js';
import { sameArray, sameJSON, formRows, makeSearch, externalIdsPayload } from '../utils.js';
import { INFO_STATUS } from '../infoStatus.js';
import { useToastStore } from '../stores/toasts.js';

//The variants in the order the select shows them; the original is 'original' here and null for the API
const VARIANTS = ['original', 'nightcore', 'daycore', 'sped_up', 'slowed'];

const props = defineProps({
    //Whether it is open: v-model
    modelValue: { type: Boolean, default: false },
    //The song as the songs store has it
    song: { type: Object, required: true }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const songs = useSongsStore();
const toasts = useToastStore();
const albumsStore = useAlbumsStore();
const artistsStore = useArtistsStore();
const genresStore = useGenresStore();
const form = ref(null);
const title = ref('');
//Other titles it shows up with; the select offers the ones it has
const aliases = ref([]);
const aliasOptions = ref([]);
const artists = ref([]);
const album = ref(null);
const track = ref('');
const disc = ref('');
const genres = ref([]);
const variant = ref('original');
const infoStatus = ref(INFO_STATUS.PENDING);
const blockMeta = ref(false);
const externalIds = ref([]);
//The change of its own cover, sent once the song is saved: null leaves it as it is
const cover = ref(null);
const isSaving = ref(false);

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

//The tagging statuses, with the same texts as the filters and the window
const infoStatusOptions = computed(function () {
    const options = [];
    for (const key of Object.keys(INFO_STATUS)) {
        const value = INFO_STATUS[key];
        options.push({
            value: value,
            label: t('radio.library.infoStatus.' + value)
        });
    }
    return options;
});

//The cover of its album: the one the song shows while it has none of its own, as the window does
const albumCover = computed(function () {
    return getAlbumCover(props.song);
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

//The whole list goes at the save, so any difference in it counts
const hasExternalIdsChanged = computed(function () {
    return !sameJSON(externalIdsPayload(externalIds.value), externalIdsPayload(props.song.external_ids));
});

//Whether the form differs from the song: the bar is lit then
const isChanged = computed(function () {
    const variantValue = variant.value === 'original' ? null : variant.value;
    return (
        title.value !== props.song.title ||
        !sameArray(aliases.value, props.song.aliases) ||
        hasArtistsChanged.value ||
        hasGenresChanged.value ||
        hasAlbumChanged.value ||
        variantValue !== props.song.variant ||
        infoStatus.value !== props.song.info_status ||
        blockMeta.value !== props.song.block_meta ||
        hasExternalIdsChanged.value ||
        cover.value !== null
    );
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
    aliases.value = [...song.aliases];
    aliasOptions.value = song.aliases.map(function (alias) {
        return { value: alias, label: alias };
    });
    artists.value = formRows(artistsStore.byId, song.artist_ids);
    const albumRows = formRows(albumsStore.byId, song.album_id === null ? [] : [song.album_id]);
    album.value = albumRows.length === 0 ? null : albumRows[0];
    track.value = numberToText(song.track);
    disc.value = numberToText(song.disc);
    genres.value = formRows(genresStore.byId, song.genre_ids);
    variant.value = song.variant === null ? 'original' : song.variant;
    infoStatus.value = song.info_status;
    blockMeta.value = song.block_meta;
    externalIds.value = song.external_ids;
    cover.value = null;
}

//The id's of the song and only the fields that differ from the song as the store has it
function buildItem() {
    const song = props.song;
    const item = {
        id: song.id
    };
    if (title.value !== song.title) {
        item.title = title.value;
    }
    if (!sameArray(aliases.value, song.aliases)) {
        item.aliases = aliases.value;
    }
    if (hasArtistsChanged.value) {
        const artistIds = idsOf(artists.value);
        item.artists = artistIds.map(function (artistId, index) {
            return {
                artist_id: artistId,
                is_primary: index === 0
            };
        });
    }
    if (hasGenresChanged.value) {
        item.genre_ids = idsOf(genres.value);
    }
    if (hasAlbumChanged.value) {
        item.albums = buildAlbums();
    }
    const variantValue = variant.value === 'original' ? null : variant.value;
    if (variantValue !== song.variant) {
        item.variant = variantValue;
    }
    if (infoStatus.value !== song.info_status) {
        item.info_status = infoStatus.value;
    }
    if (blockMeta.value !== song.block_meta) {
        item.block_meta = blockMeta.value;
    }
    if (hasExternalIdsChanged.value) {
        item.external_ids = externalIdsPayload(externalIds.value);
    }
    return item;
}

//The entries of the song on its albums: the others stay as they are, the edited one is the primary
function buildAlbums() {
    const song = props.song;
    let albumId = null;
    if (album.value !== null) {
        albumId = album.value.id;
    }
    const entries = [];
    for (const entry of song.album_songs ?? []) {
        if (entry.album_id !== song.album_id && entry.album_id !== albumId) {
            entries.push({
                album_id: entry.album_id,
                disc: entry.disc,
                track: entry.track,
                is_primary: false
            });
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

//Saves what changed, then the cover; the row the API answers goes to the store and the dialog closes. The song is saved
//even when its cover fails: the dialog closes and the error is shown
async function save() {
    isSaving.value = true;
    try {
        const item = buildItem();
        if (Object.keys(item).length > 1) {
            await songs.save([item]);
        }
    } catch (error) {
        toasts.showError(error);
        isSaving.value = false;
        return;
    }
    try {
        if (cover.value !== null) {
            await applyPictureChange('songs', props.song.id, cover.value);
            await songs.fetch([props.song.id]);
        }
    } catch (error) {
        toasts.showError(error);
    } finally {
        isSaving.value = false;
    }
    setOpen(false);
}

function setOpen(isOpen) {
    emit('update:modelValue', isOpen);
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
