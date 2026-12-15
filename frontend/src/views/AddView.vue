<template>
    <section class="page add-view container-xxl">
        <div class="header">
            <h1 class="title">{{ t('app.add.title') }}</h1>
        </div>
        <p v-if="loadError !== null" class="message error">
            {{ getApiErrorText(loadError) }}
        </p>

        <div class="panels">
            <form class="panel" @submit.prevent="sendLinks">
                <AppSheet :title="t('app.add.links')" icon="lines" :note="servicesNote">
                    <div class="body">
                        <label class="help" for="add-view-lines">{{ t('app.add.linksHint', { max: MAX_LINES }) }}</label>
                        <div class="dms-input-wrapper">
                            <textarea
                                id="add-view-lines"
                                v-model="text"
                                class="dms-input lines"
                                rows="6"
                                :aria-label="t('app.add.lines')"
                                :placeholder="t('app.add.placeholder')"
                            ></textarea>
                        </div>
                        <ul v-if="lineErrors.length > 0" class="line-errors">
                            <li v-for="lineError in lineErrors" :key="lineError.key">{{ lineError.text }}</li>
                        </ul>
                    </div>
                    <template #foot>
                        <span class="lcd-tag" :class="{ bad: lines.length > MAX_LINES }">
                            {{ t('app.add.lineTotal', { n: lines.length, max: MAX_LINES }) }}
                        </span>
                        <button
                            type="submit"
                            class="btn btn-primary"
                            :class="{ loading: isSending }"
                            :disabled="isSending || lines.length === 0 || lines.length > MAX_LINES"
                        >
                            {{ t('app.add.send') }}
                        </button>
                    </template>
                </AppSheet>
            </form>

            <form class="panel" @submit.prevent="sendFiles">
                <AppSheet :title="t('app.add.files')" icon="disc" :note="t('app.add.filesNote')">
                    <div class="body">
                        <label
                            class="tray"
                            :class="{ over: isOver }"
                            @dragover.prevent="isOver = true"
                            @dragleave="isOver = false"
                            @drop.prevent="dropFiles"
                        >
                            <input ref="fileInput" class="file" type="file" multiple :accept="ACCEPTED" @change="pickFiles" />
                            <span class="window" aria-hidden="true">
                                <span class="disc">
                                    <span class="ov-record"></span>
                                    <span class="shutter"></span>
                                    <span class="paper"></span>
                                </span>
                            </span>
                            <span class="mouth" aria-hidden="true"></span>
                            <span class="drop">{{ t('app.add.drop') }}</span>
                            <span class="drop-hint">{{ t('app.add.filesHint') }}</span>
                        </label>
                        <ul v-if="files.length > 0" class="spines">
                            <li
                                v-for="(file, index) in files"
                                :key="file.name + index"
                                class="spine"
                                :class="'ov-shell-' + (index % 8)"
                            >
                                <span class="label"><span class="title">{{ file.name }}</span></span>
                                <button
                                    type="button"
                                    class="btn btn-danger btn-icon"
                                    :title="t('app.add.removeFile')"
                                    :aria-label="t('app.add.removeFile')"
                                    @click="removeFile(index)"
                                >
                                    <i class="fa-solid fa-xmark" aria-hidden="true"></i>
                                </button>
                            </li>
                        </ul>
                    </div>
                    <template #foot>
                        <span class="lcd-tag">{{ t('app.add.fileTotal', files.length) }}</span>
                        <button
                            type="submit"
                            class="btn btn-primary"
                            :class="{ loading: isUploading }"
                            :disabled="isUploading || files.length === 0"
                        >
                            {{ t('app.add.upload') }}
                        </button>
                    </template>
                </AppSheet>
            </form>
        </div>

        <p v-if="sendError !== null && lineErrors.length === 0" class="notice">
            <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
            <span>{{ getApiErrorText(sendError) }}</span>
        </p>

        <AppSheet v-if="additions.rows.length > 0" class="results" :title="t('app.add.results')" icon="list">
            <div class="body">
                <ul class="spines" aria-live="polite">
                    <li
                        v-for="(row, index) in additions.rows"
                        :key="row.key"
                        class="spine"
                        :class="row.error !== null ? 'ov-shell-failed' : 'ov-shell-' + (index % 8)"
                    >
                        <span class="label">
                            <span class="title">{{ row.source }}</span>
                            <span v-if="row.error !== null" class="sub bad">
                                {{ getErrorText(row.error) }}<template v-if="row.message !== null">: {{ row.message }}</template>
                            </span>
                            <span v-else-if="getSummaryRest(row) !== ''" class="sub">{{ getSummaryRest(row) }}</span>
                        </span>
                        <span v-if="row.error !== null" class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                        <span v-else-if="!row.isFile && row.listed_at === null" class="lcd-tag dim">
                            <span class="ov-record spin" aria-hidden="true"></span>
                            {{ t('app.add.waiting') }}
                        </span>
                        <span v-else class="lcd-tag" :class="{ dim: row.created_ids.length === 0 }">
                            {{ getSummaryParts(row)[0] }}
                        </span>
                    </li>
                </ul>
            </div>
        </AppSheet>
    </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from '../components/AppSheet.vue';
import { INVALID_DATA_STATUS } from '../api/client.js';
import { getSourceTypes } from '../api/sources.js';
import { useAdditionsStore } from '../stores/additions.js';
import { getApiErrorText, translateErrorCode } from '../errorTexts.js';

//What the API takes at once from the links box
const MAX_LINES = 100;
//What the file picker offers: the audio the importer reads and ZIPs with it
const ACCEPTED = '.zip,.mp3,.flac,.m4a,.ogg,.opus,.webm,.wav,.aac';

const { t, te } = useI18n();
const additions = useAdditionsStore();

const types = ref([]);
const text = ref('');
const files = ref([]);
const fileInput = ref(null);
const isOver = ref(false);
const isSending = ref(false);
const isUploading = ref(false);
const loadError = ref(null);
const sendError = ref(null);

//The services the links take, named in the note of the links sheet: "YouTube"
const servicesNote = computed(function () {
    const names = [];
    for (const type of types.value) {
        names.push(getTypeLabel(type));
    }
    if (names.length === 0) {
        return null;
    }
    return t('app.add.services', { services: names.join(', ') });
});

//The lines with something on them, trimmed
const lines = computed(function () {
    const found = [];
    for (const line of text.value.split('\n')) {
        const trimmed = line.trim();
        if (trimmed !== '') {
            found.push(trimmed);
        }
    }
    return found;
});

//A 422 of the links names the line: references.<index> of the lines sent, which are the ones in the box still
const lineErrors = computed(function () {
    if (sendError.value === null || sendError.value.statusCode !== INVALID_DATA_STATUS) {
        return [];
    }
    const found = [];
    for (const [field, code] of Object.entries(sendError.value.errors)) {
        const index = Number(field.split('.')[1]);
        const text = Number.isInteger(index)
            ? t('app.add.lineError', { line: index + 1, reference: lines.value[index] ?? '', error: getErrorText(code) })
            : getErrorText(code);
        found.push({ key: field, text: text });
    }
    return found;
});

onMounted(async function () {
    try {
        types.value = await getSourceTypes();
    } catch (error) {
        loadError.value = error;
    }
});

async function sendLinks() {
    isSending.value = true;
    sendError.value = null;
    try {
        await additions.addLinks(lines.value);
        text.value = '';
    } catch (error) {
        sendError.value = error;
    } finally {
        isSending.value = false;
    }
}

async function sendFiles() {
    isUploading.value = true;
    sendError.value = null;
    try {
        await additions.addFiles(files.value);
        files.value = [];
    } catch (error) {
        sendError.value = error;
    } finally {
        isUploading.value = false;
    }
}

function pickFiles(event) {
    addFiles(event.target.files);
    //The same file can be picked again after removing it
    fileInput.value.value = '';
}

function dropFiles(event) {
    isOver.value = false;
    addFiles(event.dataTransfer.files);
}

function addFiles(list) {
    for (const file of list) {
        files.value.push(file);
    }
}

function removeFile(index) {
    files.value.splice(index, 1);
}

function getTypeLabel(type) {
    const key = 'app.sourceTypes.' + type + '.label';
    return te(key) ? t(key) : type;
}

//The codes of this page first, then the ones a playlist source shows too: invalid, channel, mix
function getErrorText(code) {
    const key = 'app.add.errors.' + code;
    if (te(key)) {
        return t(key);
    }
    return translateErrorCode(code, 'app.validation');
}

//Only what there is: "3 nuevas", "1 ya estaba"; nothing when there is none
function getSummaryParts(row) {
    const parts = [];
    if (row.created_ids.length > 0) {
        parts.push(t('app.add.created', row.created_ids.length));
    }
    if (row.known_ids.length > 0) {
        parts.push(t('app.add.known', row.known_ids.length));
    }
    if (row.skipped > 0) {
        parts.push(t('app.add.skipped', row.skipped));
    }
    if (parts.length === 0) {
        parts.push(t('app.add.nothing'));
    }
    return parts;
}

//The parts of the summary after the first one, joined: "1 ya estaba · 1 descartada"
function getSummaryRest(row) {
    const parts = getSummaryParts(row);
    const rest = parts.slice(1);
    return rest.join(' · ');
}
</script>
