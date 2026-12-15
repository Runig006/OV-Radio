<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('groups.editTitle', { name: group.name })"
        class="group-dialog group-editor-dialog"
        @update:model-value="setOpen"
    >
        <Form v-if="modelValue" ref="form" class="group-editor" @submit="save">
            <section v-if="hasPicture" class="picture-row">
                <span class="picture" :class="{ contain: kind === 'albums' }">
                    <img v-if="group.image !== null" :src="group.image" alt="">
                    <span v-else class="none">{{ t('groups.picture.none') }}</span>
                </span>
                <div class="picture-side">
                    <button
                        type="button"
                        class="btn btn-secondary"
                        :class="{ loading: isUploading }"
                        :disabled="isUploading"
                        @click="openPicker"
                    >
                        <i class="fa-solid fa-image" aria-hidden="true"></i>
                        {{ pictureText }}
                    </button>
                    <input
                        ref="picker"
                        class="picker"
                        type="file"
                        accept="image/*"
                        :aria-label="pictureText"
                        @change="onPicked"
                    >
                    <p v-if="pictureError !== null" class="problem">{{ pictureError }}</p>
                </div>
            </section>

            <FieldRow label="groups.fields.name" name="name" wide>
                <GeneralInput
                    v-model="name"
                    name="name"
                    :aria-label="t('groups.fields.name')"
                    :custom-validation-texts="{ fieldLabel: 'groups.fields.name' }"
                    rules="required"
                />
            </FieldRow>

            <FieldRow v-if="kind === 'artists'" label="groups.fields.mbid" hint="groups.fields.mbidHint" name="musicbrainz_id" wide>
                <GeneralInput
                    v-model="mbid"
                    name="musicbrainz_id"
                    :aria-label="t('groups.fields.mbid')"
                    :custom-validation-texts="{ fieldLabel: 'groups.fields.mbid' }"
                />
            </FieldRow>

            <FieldRow v-if="kind === 'albums'" label="groups.fields.year" hint="groups.fields.yearHint" name="year">
                <NumberInput
                    v-model="year"
                    name="year"
                    :min="1000"
                    :max="9999"
                    :aria-label="t('groups.fields.year')"
                    :custom-validation-texts="{ fieldLabel: 'groups.fields.year' }"
                />
            </FieldRow>

            <FieldRow v-if="kind === 'albums'" label="groups.fields.artist" name="artist" wide>
                <GeneralInput
                    v-model="artist"
                    name="artist"
                    :aria-label="t('groups.fields.artist')"
                    :custom-validation-texts="{ fieldLabel: 'groups.fields.artist' }"
                    rules="required"
                />
            </FieldRow>

            <FieldRow v-if="kind === 'genres'" label="groups.fields.aliases" hint="groups.fields.aliasesHint" name="aliases" wide>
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

            <p v-if="errorMessage !== null" class="notice">
                <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                <span>{{ errorMessage }}</span>
            </p>
            <SaveBar
                :text="barText"
                :is-lit="isChanged"
                :is-saving="isSaving"
                :save-text="t('groups.save')"
                :cancel-text="t('groups.cancel')"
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
import { updateAlbums, updateArtists, updateGenres, uploadAlbumCover, uploadArtistImage } from '../api/library.js';
import { useArtistsStore, useEntityStore } from '../stores/entities.js';
import { sameArray } from '../utils.js';
import { getApiErrorText, translateErrorCode } from '../errorTexts.js';

//The names of the fields in the keys of the API errors: <kind>.0.<field>
const FIELDS = ['name', 'musicbrainz_id', 'year', 'artist', 'aliases'];
//The codes the API gives a picture it does not take
const PICTURE_CODES = ['too_large', 'not_image'];
//The section of the locale where the texts of the codes are
const ERROR_SECTION = 'groups.errors';

const props = defineProps({
    //Whether it is open: v-model
    modelValue: { type: Boolean, default: false },
    //artists, albums or genres
    kind: { type: String, required: true },
    //The group as the store has it
    group: { type: Object, required: true }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const artistsStore = useArtistsStore();
const form = ref(null);
const picker = ref(null);
const name = ref('');
const mbid = ref('');
const year = ref('');
const artist = ref('');
const aliases = ref([]);
const aliasOptions = ref([]);
const isSaving = ref(false);
const isUploading = ref(false);
const errorMessage = ref(null);
const pictureError = ref(null);

//Artists and albums have a picture; a genre does not
const hasPicture = computed(function () {
    return props.kind !== 'genres';
});

const pictureText = computed(function () {
    if (props.kind === 'albums') {
        return t('groups.picture.changeCover');
    }
    return t('groups.picture.changePhoto');
});

//Whether the form differs from the group: the bar is lit then
const isChanged = computed(function () {
    return Object.keys(buildItem()).length > 1;
});

const barText = computed(function () {
    return isChanged.value ? t('app.form.changed') : t('app.form.unchanged');
});

//The form starts again from the group each time it opens
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        fill();
    }
});

//The fields of the group as the store has it
function fill() {
    const group = props.group;
    name.value = group.name;
    errorMessage.value = null;
    pictureError.value = null;
    if (props.kind === 'artists') {
        mbid.value = textOf(group.musicbrainz_id);
    }
    if (props.kind === 'albums') {
        year.value = numberToText(group.extras.year);
        artist.value = artistNameOf(group.extras.artist_id);
    }
    if (props.kind === 'genres') {
        aliases.value = [...aliasesOf(group)];
        aliasOptions.value = aliasOptionsOf(aliasesOf(group));
    }
}

//The group's id and only the fields that differ from the group as the store has it
function buildItem() {
    const group = props.group;
    const item = {
        id: group.id
    };
    if (name.value.trim() !== group.name) {
        item.name = name.value.trim();
    }
    if (props.kind === 'artists') {
        const mbidValue = mbid.value.trim();
        if (mbidValue !== textOf(group.musicbrainz_id)) {
            item.musicbrainz_id = mbidValue === '' ? null : mbidValue;
        }
    }
    if (props.kind === 'albums') {
        const yearValue = textToNumber(year.value);
        if (yearValue !== group.extras.year) {
            item.year = yearValue;
        }
        const artistName = artist.value.trim();
        if (artistName !== artistNameOf(group.extras.artist_id)) {
            item.artist = { name: artistName };
        }
    }
    if (props.kind === 'genres') {
        if (!sameArray(aliases.value, aliasesOf(group))) {
            item.aliases = aliases.value;
        }
    }
    return item;
}

//Saves what changed; the rows the API answers go to the store and the dialog closes
async function save() {
    const item = buildItem();
    isSaving.value = true;
    errorMessage.value = null;
    try {
        const rows = await sendChanges(item);
        const store = useEntityStore(props.kind);
        store.put(rows);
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

//The call of the API for the kind of the group
function sendChanges(item) {
    //Only the kind of the group gets the item
    if (props.kind === 'artists') {
        return updateArtists([item]);
    }
    if (props.kind === 'albums') {
        return updateAlbums([item]);
    }
    return updateGenres([item]);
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

//Opens the file picker of the picture; the picker is hidden
function openPicker() {
    picker.value.click();
}

//The new picture goes up at once; the API answers the item with its new image, and the store takes it
async function onPicked(event) {
    const input = event.target;
    const file = input.files[0];
    input.value = '';
    if (file === undefined) {
        return;
    }
    isUploading.value = true;
    pictureError.value = null;
    try {
        let item = null;
        if (props.kind === 'artists') {
            item = await uploadArtistImage(props.group.id, file);
        } else {
            item = await uploadAlbumCover(props.group.id, file);
        }
        const store = useEntityStore(props.kind);
        store.put([item]);
    } catch (error) {
        pictureError.value = pictureErrorOf(error);
    } finally {
        isUploading.value = false;
    }
}

//A refused picture says why in words; any other error the way the other views show it
function pictureErrorOf(error) {
    if (error.statusCode !== INVALID_DATA_STATUS) {
        return getApiErrorText(error);
    }
    const code = Object.values(error.errors)[0];
    if (PICTURE_CODES.includes(code)) {
        return translateErrorCode(code, ERROR_SECTION);
    }
    return getApiErrorText(error);
}

function setOpen(isOpen) {
    emit('update:modelValue', isOpen);
}

//The name of an artist the store has; empty while it is not there
function artistNameOf(artistId) {
    const row = artistsStore.byId[artistId];
    if (row === undefined) {
        return '';
    }
    return row.name;
}

//The aliases of a genre come in its extras; [] while they are not there
function aliasesOf(group) {
    if (group.extras === undefined || group.extras === null || group.extras.aliases === undefined || group.extras.aliases === null) {
        return [];
    }
    return group.extras.aliases;
}

//The aliases as the select shows them: the value is the text itself
function aliasOptionsOf(list) {
    const options = [];
    for (const alias of list) {
        options.push({
            value: alias,
            label: alias
        });
    }
    return options;
}

function textOf(value) {
    if (value === null || value === undefined) {
        return '';
    }
    return String(value);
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
