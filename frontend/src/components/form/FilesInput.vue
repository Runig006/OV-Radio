<template>
    <div class="files-input">
        <label
            class="tray"
            :class="{ over: isOver }"
            @dragover.prevent="isOver = true"
            @dragleave="isOver = false"
            @drop.prevent="dropFiles"
        >
            <input
                class="file"
                type="file"
                multiple
                :name="name"
                :accept="ACCEPT"
                :aria-label="t(label)"
                @change="pickFiles"
            />
            <span class="window" aria-hidden="true">
                <span class="disc">
                    <span class="ov-record"></span>
                    <span class="shutter"></span>
                    <span class="paper"></span>
                </span>
            </span>
            <span class="mouth" aria-hidden="true"></span>
            <span class="drop">{{ t('radio.upload.drop') }}</span>
            <span v-if="hint !== null" class="drop-hint">{{ t(hint) }}</span>
            <span class="drop-hint">{{ t('radio.upload.formats') }}</span>
        </label>
        <p v-if="refusedNames.length > 0" class="files-error" aria-live="polite">
            {{ t('radio.upload.refused', { names: refusedNames.join(', ') }) }}
        </p>
        <ul v-if="rows.length > 0" class="files-rows">
            <li v-for="row in rows" :key="row.key" class="files-row">
                <span class="files-name">{{ row.name }}</span>
                <progress class="files-progress" :max="row.size" :value="row.sent"></progress>
                <span class="files-state" aria-live="polite">{{ stateText(row) }}</span>
                <div class="files-actions">
                    <button
                        v-if="row.state === FAILED"
                        type="button"
                        class="btn btn-icon btn-secondary"
                        :aria-label="t('radio.upload.retry')"
                        :title="t('radio.upload.retry')"
                        @click="retryRow(row.key)"
                    >
                        <i class="fa-solid fa-rotate" aria-hidden="true"></i>
                    </button>
                    <button
                        type="button"
                        class="btn btn-icon btn-danger"
                        :aria-label="t('radio.upload.remove', { name: row.name })"
                        :title="t('radio.upload.remove', { name: row.name })"
                        @click="removeRow(row.key)"
                    >
                        <i class="fa-solid fa-trash" aria-hidden="true"></i>
                    </button>
                </div>
                <p v-if="row.state === FAILED" class="files-error">{{ row.errorText }}</p>
            </li>
        </ul>
    </div>
</template>

<script setup>
import { onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { Upload } from 'tus-js-client';

//Files that go to the backend as soon as they are picked, with TUS: a cut upload goes on where it was. The value is the list of {id, name} once all of them are there, and null meanwhile
defineOptions({ inheritAttrs: false });

//The audio the importer reads; the picker offers them by name too, since many systems send no type for them
const ACCEPTED_EXTENSIONS = ['.mp3', '.flac', '.wav', '.m4a', '.aac', '.ogg', '.oga', '.opus', '.wma', '.aif', '.aiff', '.ape', '.wv', '.mka', '.webm'];
//The archives the backend opens: every audio inside one becomes a song
const ARCHIVE_EXTENSIONS = ['.zip', '.rar', '.7z'];
const ACCEPT = 'audio/*,' + ACCEPTED_EXTENSIONS.join(',') + ',' + ARCHIVE_EXTENSIONS.join(',');
const UPLOAD_ENDPOINT = '/api/uploads';
const CHUNK_SIZE = 8 * 1024 * 1024;
const RETRY_DELAYS = [0, 1000, 3000, 5000, 10000, 20000, 30000];
const WAITING = 'waiting';
const SENDING = 'sending';
const DONE = 'done';
const FAILED = 'failed';
const STATE_TEXT_KEYS = {
    waiting: 'radio.upload.waiting',
    done: 'radio.upload.done',
    failed: 'radio.upload.failed',
};

const emit = defineEmits(['update:modelValue']);
const props = defineProps({
    modelValue: { default: null },
    name: { type: String, required: true },
    //The i18n keys of the label and of its hint
    label: { type: String, required: true },
    hint: { type: String, default: null },
});

const { t } = useI18n();
//{key, name, size, sent, state, errorText, id}
const rows = ref([]);
//The names of the files of the last pick or drop that are neither audio nor an archive; the list starts over with each one
const refusedNames = ref([]);
const isOver = ref(false);
//The tus uploads and the picked files by row key: outside the reactive state
const uploads = new Map();
const pickedFiles = new Map();
let nextKey = 0;

//A form sent and started over: its rows go
watch(
    function () {
        return props.modelValue;
    },
    function (value) {
        if (value !== null && value !== undefined) {
            return;
        }
        if (rows.value.length > 0 && rows.value.every(isDone)) {
            clearRows();
        }
    }
);

onBeforeUnmount(function () {
    for (const row of rows.value) {
        if (row.state === SENDING) {
            const upload = uploads.get(row.key);
            if (upload !== undefined) {
                const aborting = upload.abort();
                aborting.catch(ignoreError);
            }
        }
    }
});

function pickFiles(event) {
    const input = event.target;
    takeFiles(input.files);
    //Emptied, so the same file can be picked again
    input.value = '';
}

function dropFiles(event) {
    isOver.value = false;
    takeFiles(event.dataTransfer.files);
}

//The files of a pick or a drop: the audio and the archives go to the rows, the rest is named under the tray
function takeFiles(list) {
    refusedNames.value = [];
    const refused = [];
    for (const file of list) {
        if (isAccepted(file)) {
            addRow(file);
        } else {
            refused.push(file.name);
        }
    }
    refusedNames.value = refused;
    emitValue();
    sendNext();
}

//Audio by its type or by its name, or an archive by its name
function isAccepted(file) {
    if (file.type.startsWith('audio/')) {
        return true;
    }
    if (hasExtension(file.name, ACCEPTED_EXTENSIONS)) {
        return true;
    }
    if (hasExtension(file.name, ARCHIVE_EXTENSIONS)) {
        return true;
    }
    return false;
}

//The name ends with one of the extensions, whatever its case
function hasExtension(name, extensions) {
    const lower = name.toLowerCase();
    for (const extension of extensions) {
        if (lower.endsWith(extension)) {
            return true;
        }
    }
    return false;
}

function addRow(file) {
    const key = nextKey++;
    rows.value.push({
        key: key,
        name: file.name,
        size: file.size,
        sent: 0,
        state: WAITING,
        errorText: '',
        id: null,
    });
    pickedFiles.set(key, file);
}

//One file at a time, in order
function sendNext() {
    if (findRowByState(SENDING) !== null) {
        return;
    }
    const next = findRowByState(WAITING);
    if (next !== null) {
        startRow(next);
    }
}

async function startRow(row) {
    const key = row.key;
    const file = pickedFiles.get(key);
    row.state = SENDING;
    row.sent = 0;
    row.errorText = '';
    const upload = new Upload(file, {
        endpoint: UPLOAD_ENDPOINT,
        chunkSize: CHUNK_SIZE,
        retryDelays: RETRY_DELAYS,
        metadata: { filename: file.name },
        removeFingerprintOnSuccess: true,
        onProgress: function (bytesSent) {
            const current = currentRow(key, upload);
            if (current !== null) {
                current.sent = bytesSent;
            }
        },
        onSuccess: function () {
            const current = currentRow(key, upload);
            if (current === null) {
                return;
            }
            current.state = DONE;
            current.sent = current.size;
            current.id = lastPart(upload.url);
            emitValue();
            sendNext();
        },
        onError: function (error) {
            const current = currentRow(key, upload);
            if (current === null) {
                return;
            }
            markFailed(current, describeError(error));
            sendNext();
        },
    });
    uploads.set(key, upload);
    try {
        //A file left half way, even before a reload, goes on
        const previous = await upload.findPreviousUploads();
        if (currentRow(key, upload) === null) {
            return;
        }
        if (previous.length > 0) {
            upload.resumeFromPreviousUpload(previous[0]);
        }
        upload.start();
    } catch (error) {
        const current = currentRow(key, upload);
        if (current !== null) {
            markFailed(current, describeError(error));
            sendNext();
        }
    }
}

function markFailed(row, text) {
    row.state = FAILED;
    row.errorText = text;
    emitValue();
}

function retryRow(key) {
    const row = findRow(key);
    if (row === null) {
        return;
    }
    row.state = WAITING;
    row.errorText = '';
    emitValue();
    sendNext();
}

//A row goes; a started upload is cancelled, and the backend cleans the part it left
function removeRow(key) {
    const upload = uploads.get(key);
    if (upload !== undefined) {
        const aborting = upload.abort(true);
        aborting.catch(ignoreError);
    }
    uploads.delete(key);
    pickedFiles.delete(key);
    const index = indexOfRow(key);
    if (index !== -1) {
        rows.value.splice(index, 1);
    }
    emitValue();
    sendNext();
}

function clearRows() {
    uploads.clear();
    pickedFiles.clear();
    rows.value = [];
}

function emitValue() {
    emit('update:modelValue', buildValue());
}

//Null while a file is not done; the list of {id, name} in order once all are
function buildValue() {
    if (rows.value.length === 0) {
        return null;
    }
    const files = [];
    for (const row of rows.value) {
        if (row.state !== DONE) {
            return null;
        }
        files.push({
            id: row.id,
            name: row.name,
        });
    }
    return files;
}

function stateText(row) {
    if (row.state === SENDING) {
        return t('radio.upload.progress', { percent: percentOf(row) });
    }
    return t(STATE_TEXT_KEYS[row.state]);
}

function percentOf(row) {
    if (row.size === 0) {
        return 0;
    }
    return Math.floor((row.sent * 100) / row.size);
}

function isDone(row) {
    return row.state === DONE;
}

function indexOfRow(key) {
    for (let index = 0; index < rows.value.length; index++) {
        if (rows.value[index].key === key) {
            return index;
        }
    }
    return -1;
}

function findRow(key) {
    const index = indexOfRow(key);
    if (index === -1) {
        return null;
    }
    return rows.value[index];
}

function findRowByState(state) {
    for (const row of rows.value) {
        if (row.state === state) {
            return row;
        }
    }
    return null;
}

//The row of an upload that is still the one of its row; null for an upload that was removed
function currentRow(key, upload) {
    if (uploads.get(key) !== upload) {
        return null;
    }
    return findRow(key);
}

//The status and the body the server answered; the message when there is no answer
function describeError(error) {
    const response = error.originalResponse;
    if (response) {
        return response.getStatus() + ': ' + response.getBody();
    }
    return error.message;
}

//The id of an upload is the last part of its url
function lastPart(url) {
    const parts = url.split('/');
    return parts[parts.length - 1];
}

//The backend cleans up the uploads that a cancelled promise leaves behind
function ignoreError() {}
</script>
