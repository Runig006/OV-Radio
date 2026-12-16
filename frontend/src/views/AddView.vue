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
                        <GeneralInput v-model="reference" name="reference" label="radio.add.ref" />
                        <p class="help">{{ t('radio.add.refHint') }}</p>
                    </div>
                    <template #foot>
                        <button
                            type="submit"
                            class="btn btn-primary"
                            :class="{ loading: isSending }"
                            :disabled="isSending || type === null || reference.trim() === ''"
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
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import AppSheet from '../components/AppSheet.vue';
import { addDownload, getDownloadTypes } from '../api/downloads.js';

//Adds one download: the type of the source and a link or id of it. The backend answers 202 {queued: true}; its errors
//(422 and 409 among them) are shown with the text it sends
const { t } = useI18n();
const types = ref(null);
const type = ref(null);
const reference = ref('');
const loadError = ref(null);
const sendError = ref(null);
const answer = ref(null);
const isSending = ref(false);

const typeOptions = computed(function () {
    const options = [];
    for (const item of types.value ?? []) {
        options.push({ value: item.type, label: item.type + ' (' + item.module + ')' });
    }
    return options;
});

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

//A reference written as JSON is sent as the ref object; anything else is a link or id, sent as text for the type to parse
function buildBody() {
    const text = reference.value.trim();
    if (text.startsWith('{')) {
        try {
            return { type: type.value, ref: JSON.parse(text) };
        } catch {
            //Not JSON after all: it goes as text and the backend says what it thinks
        }
    }
    return { type: type.value, text: text };
}

async function send() {
    sendError.value = null;
    answer.value = null;
    isSending.value = true;
    const body = buildBody();
    try {
        await addDownload(body);
        answer.value = t('radio.add.queued', { text: reference.value.trim() });
        reference.value = '';
    } catch (error) {
        sendError.value = error;
    } finally {
        isSending.value = false;
    }
}
</script>
