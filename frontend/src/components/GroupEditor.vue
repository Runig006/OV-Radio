<template>
    <AppDialog
        :model-value="modelValue"
        :title="titleText"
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

            <FieldRow v-if="kind === 'albums'" label="groups.fields.artists" hint="groups.fields.artistsHint" name="artists" wide>
                <SelectInput
                    v-model="artists"
                    name="artists"
                    multiple
                    allow-empty
                    :simple-value="false"
                    value-by="id"
                    text-by="name"
                    :options="searchArtists"
                    :aria-label="t('groups.fields.artists')"
                    :custom-validation-texts="{ fieldLabel: 'groups.fields.artists' }"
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
                :save-text="saveText"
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
import { sameArray } from '../utils.js';
import { getApiErrorText } from '../errorTexts.js';

//Suggestions of the artist select at most
const MAX_SUGGESTIONS = 20;

const props = defineProps({
    //Whether it is open: v-model
    modelValue: { type: Boolean, default: false },
    //artists, albums or genres
    kind: { type: String, required: true },
    //The group as the store has it; null makes a new one
    group: { type: Object, default: null }
});
const emit = defineEmits(['update:modelValue', 'saved']);

const { t } = useI18n();
const artistsStore = useArtistsStore();
const name = ref('');
const year = ref('');
//The artists of an album in their order, as the rows {id, name} the select shows; none is various artists
const artists = ref([]);
const aliases = ref([]);
const aliasOptions = ref([]);
const isSaving = ref(false);
const errorMessage = ref(null);

const isNew = computed(function () {
    return props.group === null;
});

const titleText = computed(function () {
    if (isNew.value) {
        return t('groups.newTitle.' + props.kind);
    }
    return t('groups.editTitle', { name: props.group.name });
});

const saveText = computed(function () {
    if (isNew.value) {
        return t('groups.create');
    }
    return t('groups.save');
});

//Whether the form differs from the group: the bar is lit then
const isChanged = computed(function () {
    if (isNew.value) {
        return name.value.trim() !== '';
    }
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
    if (isNew.value) {
        name.value = '';
        year.value = '';
        artists.value = [];
        aliases.value = [];
        aliasOptions.value = [];
        errorMessage.value = null;
        return;
    }
    const group = props.group;
    name.value = group.name;
    errorMessage.value = null;
    if (props.kind === 'albums') {
        year.value = numberToText(group.year);
        artists.value = formRows(artistsStore.byId, group.artist_ids);
    }
    if (props.kind === 'genres') {
        aliases.value = [...group.aliases];
        aliasOptions.value = aliasOptionsOf(group.aliases);
    }
}

//The group's id and only the fields that differ from the group as the store has it
function buildItem() {
    if (isNew.value) {
        return newItem();
    }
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
        if (!sameArray(idsOf(artists.value), group.artist_ids)) {
            item.artist_ids = idsOf(artists.value);
        }
    }
    if (props.kind === 'genres') {
        if (!sameArray(aliases.value, group.aliases)) {
            item.aliases = aliases.value;
        }
    }
    return item;
}

//The fields of a new item: no id, the name trimmed and the kind's own fields
function newItem() {
    const item = {
        name: name.value.trim()
    };
    if (props.kind === 'albums') {
        item.year = textToNumber(year.value);
        item.artist_ids = idsOf(artists.value);
    }
    if (props.kind === 'genres') {
        item.aliases = aliases.value;
    }
    return item;
}

//Saves what changed; the rows the API answers go to the store and the dialog closes
//The name of an artist or album that already exists answers the one there is, untouched
async function save() {
    const item = buildItem();
    let rows = [];
    isSaving.value = true;
    errorMessage.value = null;
    try {
        rows = await useEntityStore(props.kind).save([item]);
    } catch (error) {
        errorMessage.value = getApiErrorText(error);
        return;
    } finally {
        isSaving.value = false;
    }
    setOpen(false);
    emit('saved', rows[0]);
}

function setOpen(isOpen) {
    emit('update:modelValue', isOpen);
}

//The artists of the library that match the text typed
async function searchArtists(query) {
    const rows = await artistsStore.search(query ?? '', MAX_SUGGESTIONS);
    const options = [];
    for (const row of rows) {
        options.push({ id: row.id, name: row.name });
    }
    return options;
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
