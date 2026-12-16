<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('groups.editTitle', { name: group.name })"
        class="group-dialog group-editor-dialog"
        @update:model-value="setOpen"
    >
        <Form v-if="modelValue" ref="form" class="group-editor" @submit="save">
            <FieldRow label="groups.fields.name" name="name" wide>
                <GeneralInput
                    v-model="name"
                    name="name"
                    :aria-label="t('groups.fields.name')"
                    :custom-validation-texts="{ fieldLabel: 'groups.fields.name' }"
                    rules="required"
                />
            </FieldRow>

            <FieldRow v-if="kind === 'albums'" label="groups.fields.year" hint="groups.fields.yearHint" name="year">
                <NumberInput
                    v-model="year"
                    stepper
                    name="year"
                    :min="1000"
                    :max="9999"
                    :aria-label="t('groups.fields.year')"
                    :custom-validation-texts="{ fieldLabel: 'groups.fields.year' }"
                />
            </FieldRow>

            <FieldRow v-if="kind === 'albums'" label="groups.fields.artist" name="artist" wide>
                <SelectInput
                    v-model="artist"
                    name="artist"
                    :simple-value="false"
                    value-by="id"
                    text-by="name"
                    :options="searchArtists"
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
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import NumberInput from '@doubledot/dmsc/components/form/inputs/numberInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import { useArtistsStore, useEntityStore } from '../stores/library.js';
import { fold, sameArray } from '../utils.js';
import { getApiErrorText } from '../errorTexts.js';

//Suggestions of the artist select at most
const MAX_SUGGESTIONS = 20;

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
const name = ref('');
const year = ref('');
//The artist of an album, as the row {id, name} the select shows
const artist = ref(null);
const aliases = ref([]);
const aliasOptions = ref([]);
const isSaving = ref(false);
const errorMessage = ref(null);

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
        if (props.kind === 'albums') {
            artistsStore.ensureLoaded().catch(function () {});
        }
    }
});

//The fields of the group as the store has it
function fill() {
    const group = props.group;
    name.value = group.name;
    errorMessage.value = null;
    if (props.kind === 'albums') {
        year.value = numberToText(group.year);
        const row = artistsStore.byId[group.artist_id];
        artist.value = row === undefined ? { id: group.artist_id, name: '' } : row;
    }
    if (props.kind === 'genres') {
        aliases.value = [...group.aliases];
        aliasOptions.value = aliasOptionsOf(group.aliases);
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
    if (props.kind === 'albums') {
        const yearValue = textToNumber(year.value);
        if (yearValue !== group.year) {
            item.year = yearValue;
        }
        if (artist.value !== null && artist.value.id !== group.artist_id) {
            item.artist_id = artist.value.id;
        }
    }
    if (props.kind === 'genres') {
        if (!sameArray(aliases.value, group.aliases)) {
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
        await useEntityStore(props.kind).save([item]);
    } catch (error) {
        errorMessage.value = getApiErrorText(error);
        return;
    } finally {
        isSaving.value = false;
    }
    setOpen(false);
}

function setOpen(isOpen) {
    emit('update:modelValue', isOpen);
}

//The artists of the library that match the text typed, on the rows loaded
async function searchArtists(query) {
    const wanted = fold(query ?? '');
    const options = [];
    for (const row of artistsStore.rows) {
        if (fold(row.name).includes(wanted)) {
            options.push({ id: row.id, name: row.name });
            if (options.length >= MAX_SUGGESTIONS) {
                break;
            }
        }
    }
    return options;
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
