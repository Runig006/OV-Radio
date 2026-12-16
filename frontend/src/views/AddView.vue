<template>
    <section class="page add-view container-xxl">
        <div class="header">
            <h1 class="title">{{ t('radio.add.title') }}</h1>
        </div>
        <p v-if="loadError !== null" class="message error">{{ errorText(loadError) }}</p>
        <p v-else-if="types !== null && types.length === 0" class="message">{{ t('radio.add.noTypes') }}</p>

        <div class="panels">
            <form class="panel" @submit.prevent="send">
                <AppSheet :title="t('radio.add.sheet')" icon="plus">
                    <div class="body">
                        <SelectInput v-model="type" name="type" label="radio.add.type" :options="typeOptions" />
                        <ModuleSettingsForm
                            v-if="selectedType !== null"
                            v-model="reference"
                            :definitions="selectedType.fields"
                            :module-name="selectedType.module"
                            group="refs"
                        />
                    </div>
                    <template #foot>
                        <button
                            type="submit"
                            class="btn btn-primary"
                            :class="{ loading: isSending }"
                            :disabled="isSending || selectedType === null || !isComplete"
                        >
                            {{ t('radio.add.send') }}
                        </button>
                    </template>
                </AppSheet>
            </form>
        </div>

        <p v-if="sendError !== null" class="notice">
            <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
            <span>{{ errorText(sendError) }}</span>
        </p>
        <p v-else-if="answer !== null" class="notice" aria-live="polite">
            <span class="lcd-tag">{{ t('app.form.done') }}</span>
            <span>{{ answer }}</span>
        </p>
    </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import AppSheet from '../components/AppSheet.vue';
import ModuleSettingsForm from '../components/ModuleSettingsForm.vue';
import { addDownload, getDownloadTypes } from '../api/downloads.js';
import { refText } from '../utils.js';

//Adds one download: the type of the source and its ref, drawn from the fields its module asks for. The backend answers
//202 {queued: true}, or {queued: false} when the same download is already in the queue; its errors (422 when the module
//cannot read the ref) are shown with the text it sends
const { t, te } = useI18n();
const types = ref(null);
const type = ref(null);
const reference = ref({});
const loadError = ref(null);
const sendError = ref(null);
const answer = ref(null);
const isSending = ref(false);

//The type chosen, with its module and the fields of its ref
const selectedType = computed(function () {
    for (const item of types.value ?? []) {
        if (item.type === type.value) {
            return item;
        }
    }
    return null;
});

//Every required field has a value
const isComplete = computed(function () {
    for (const field of selectedType.value.fields) {
        const value = reference.value[field.key];
        if (field.required === true && (value === null || value === undefined || value === '')) {
            return false;
        }
    }
    return true;
});

const typeOptions = computed(function () {
    const options = [];
    for (const item of types.value ?? []) {
        options.push({ value: item.type, label: getTypeLabel(item.type) });
    }
    return options;
});

//The label of a type from app.sourceTypes; the type itself when none is written
function getTypeLabel(type) {
    const key = "app.sourceTypes['" + type + "'].label";
    return te(key) ? t(key) : type;
}

onMounted(async function () {
    try {
        types.value = await getDownloadTypes();
        if (types.value.length > 0) {
            type.value = types.value[0].type;
        }
    } catch (error) {
        loadError.value = error;
    }
});

//The status and the detail as the backend wrote them; a detail that is not text (a 422 of the validation) goes as JSON
function errorText(error) {
    const detail = typeof error.detail === 'string' ? error.detail : JSON.stringify(error.detail);
    return error.statusCode + ': ' + detail;
}

async function send() {
    sendError.value = null;
    answer.value = null;
    isSending.value = true;
    const body = { type: type.value, ref: reference.value };
    try {
        const result = await addDownload(body);
        const key = result.queued ? 'radio.add.queued' : 'radio.add.alreadyQueued';
        answer.value = t(key, { text: refText(body.ref) });
        reference.value = {};
    } catch (error) {
        sendError.value = error;
    } finally {
        isSending.value = false;
    }
}
</script>
