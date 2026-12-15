<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('app.musicbrainzCreator.title.' + kind)"
        class="musicbrainz-creator-dialog"
        @update:model-value="setOpen"
    >
        <Form v-if="modelValue" ref="form" class="musicbrainz-creator" @submit="create">
            <GeneralInput
                v-model="reference"
                name="reference"
                label="app.musicbrainzCreator.field"
                :aria-label="t('app.musicbrainzCreator.field')"
                :custom-validation-texts="{ fieldLabel: 'app.musicbrainzCreator.field' }"
            />
            <p class="hint">{{ t('app.musicbrainzCreator.hint.' + kind) }}</p>

            <p v-if="found !== null" class="notice">
                <span>{{ t('app.musicbrainzCreator.already', { name: found.name }) }}</span>
                <button type="button" class="btn btn-secondary" @click="openFound">
                    {{ t('app.musicbrainzCreator.open') }}
                </button>
            </p>
            <p v-if="errorMessage !== null" class="notice">
                <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                <span>{{ errorMessage }}</span>
            </p>
            <SaveBar
                :text="barText"
                :is-lit="isReady"
                :is-always-lit="true"
                :is-saving="isSaving"
                :save-text="t('app.musicbrainzCreator.create')"
                :cancel-text="t('app.musicbrainzCreator.cancel')"
                @cancel="setOpen(false)"
            />
        </Form>
    </AppDialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { Form } from 'vee-validate';
import { useRouter } from 'vue-router';
import AppDialog from './AppDialog.vue';
import SaveBar from './SaveBar.vue';
import GeneralInput from './form/GeneralInput.vue';
import { INVALID_DATA_STATUS } from '../api/client.js';
import { createFromMusicBrainz } from '../api/library.js';
import { useEntityStore } from '../stores/entities.js';
import { useListingsStore } from '../stores/listings.js';
import { getApiErrorText, translateErrorCode } from '../errorTexts.js';

//The page each kind opens, by its route name
const ROUTE_NAMES = {
    artists: 'library-artist',
    albums: 'library-album'
};

const props = defineProps({
    //Whether it is open: v-model
    modelValue: { type: Boolean, default: false },
    //What it creates: 'artists' or 'albums'
    kind: { type: String, required: true }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const router = useRouter();
const form = ref(null);
const reference = ref('');
const isSaving = ref(false);
const errorMessage = ref(null);
//The row that was already in the library, when the API says so
const found = ref(null);

//The bar is lit, and Crear can be pressed, only with something typed and nothing being asked
const isReady = computed(function () {
    return reference.value.trim() !== '' && !isSaving.value;
});

const barText = computed(function () {
    return isSaving.value ? t('app.musicbrainzCreator.asking') : t('app.musicbrainzCreator.ready');
});

//Each time it opens it starts empty
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        reset();
    }
});

function reset() {
    reference.value = '';
    isSaving.value = false;
    errorMessage.value = null;
    found.value = null;
}

//Asks the API for the link or the id. A new row goes to its page; a row already there waits for the Abrir button
async function create() {
    const store = useEntityStore(props.kind);
    const text = reference.value.trim();
    isSaving.value = true;
    errorMessage.value = null;
    found.value = null;
    let answer;
    try {
        answer = await createFromMusicBrainz(props.kind, text);
        store.put([answer.item]);
        //Only a created row has to show in its list; a row already there is not new
        if (answer.created) {
            const listings = useListingsStore();
            listings.add(props.kind, answer.item.id);
        }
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
    if (answer.created) {
        openItem(answer.item);
    } else {
        found.value = answer.item;
    }
}

//The code of the reference goes under the field; any other error is shown as the text of the error
function showErrors(error) {
    const code = error.errors.reference;
    if (code === undefined) {
        errorMessage.value = getApiErrorText(error);
        return;
    }
    form.value.setFieldError('reference', translateCode(code));
}

function translateCode(code) {
    //A link to another kind of thing needs to say which kind was expected
    const name = code === 'wrong_type' ? code + '.' + props.kind : code;
    return translateErrorCode(name, 'app.musicbrainzCreator.errors');
}

//The row's page opens and the dialog closes
function openItem(item) {
    setOpen(false);
    router.push({ name: ROUTE_NAMES[props.kind], params: { id: item.id } });
}

//The Abrir button of a row that was already there
function openFound() {
    openItem(found.value);
}

function setOpen(isOpen) {
    emit('update:modelValue', isOpen);
}
</script>
