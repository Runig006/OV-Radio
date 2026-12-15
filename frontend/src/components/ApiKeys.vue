<template>
    <AppSheet class="api-keys" :title="t('app.profile.keys.title')" icon="note" :intro="t('app.profile.keys.hint')">
        <div class="body">
            <p v-if="errorMessage !== null" class="notice">
                <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                <span>{{ errorMessage }}</span>
            </p>
            <div v-if="created !== null" class="new-key">
                <label class="text" for="api-keys-new">
                    {{ t('app.profile.keys.copyNow', { name: created.api_key.name }) }}
                </label>
                <div class="row">
                    <div class="dms-input-wrapper">
                        <input
                            id="api-keys-new"
                            ref="keyInput"
                            type="text"
                            class="dms-input"
                            readonly
                            :value="created.key"
                            @focus="selectKey"
                        >
                    </div>
                    <button type="button" class="btn btn-primary" @click="copyKey">
                        {{ isCopied ? t('app.profile.keys.copied') : t('app.profile.keys.copy') }}
                    </button>
                </div>
            </div>
            <p v-if="isLoaded && keys.length === 0" class="notice">
                <span class="lcd-tag dim">{{ t('app.form.nothing') }}</span>
                <span>{{ t('app.profile.keys.empty') }}</span>
            </p>
            <ul v-else-if="isLoaded" class="spines">
                <li
                    v-for="apiKey in keys"
                    :key="apiKey.id"
                    class="spine"
                    :class="'ov-shell-' + (apiKey.id % 8)"
                >
                    <span class="label">
                        <span class="title">{{ apiKey.name }}</span>
                        <span class="sub">{{ t('app.profile.keys.createdAt', { date: formatDate(apiKey.created_at) }) }}</span>
                    </span>
                    <button
                        type="button"
                        class="btn btn-danger btn-icon"
                        :title="t('app.profile.keys.delete')"
                        :aria-label="t('app.profile.keys.delete')"
                        @click="deleteKey(apiKey)"
                    >
                        <i class="fa-solid fa-trash" aria-hidden="true"></i>
                    </button>
                </li>
            </ul>
        </div>
        <template #foot>
            <form class="key-form" @submit.prevent="createKey">
                <div class="dms-input-wrapper">
                    <input
                        v-model="newName"
                        type="text"
                        class="dms-input"
                        maxlength="255"
                        :placeholder="t('app.profile.keys.name')"
                        :aria-label="t('app.profile.keys.name')"
                    >
                </div>
                <button
                    type="submit"
                    class="btn btn-primary"
                    :class="{ loading: isCreating }"
                    :disabled="isCreating || newName.trim() === ''"
                >
                    <i class="fa-solid fa-plus"></i> {{ t('app.profile.keys.create') }}
                </button>
            </form>
        </template>
    </AppSheet>
</template>

<script setup>
import { onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from './AppSheet.vue';
import { createApiKey, deleteApiKey, getApiKeys } from '../api/apiKeys.js';
import { getApiErrorText } from '../errorTexts.js';

const { t, locale } = useI18n();
const keys = ref([]);
const isLoaded = ref(false);
const created = ref(null);
const newName = ref('');
const isCopied = ref(false);
const isCreating = ref(false);
const errorMessage = ref(null);
const keyInput = ref(null);

onMounted(loadKeys);

async function loadKeys() {
    try {
        keys.value = await getApiKeys();
        isLoaded.value = true;
    } catch (error) {
        errorMessage.value = getApiErrorText(error);
    }
}

//Any name: one key per player or tool, so each one can be deleted on its own
async function createKey() {
    const name = newName.value.trim();
    if (name === '') {
        return;
    }
    errorMessage.value = null;
    isCreating.value = true;
    try {
        const answer = await createApiKey(name);
        created.value = answer;
        isCopied.value = false;
        keys.value.push(answer.api_key);
        newName.value = '';
    } catch (error) {
        errorMessage.value = getApiErrorText(error);
    } finally {
        isCreating.value = false;
    }
}

async function deleteKey(apiKey) {
    if (!window.confirm(t('app.profile.keys.deleteConfirm', { name: apiKey.name }))) {
        return;
    }
    errorMessage.value = null;
    try {
        await deleteApiKey(apiKey.id);
    } catch (error) {
        errorMessage.value = getApiErrorText(error);
        return;
    }
    const index = keys.value.findIndex(function (item) {
        return item.id === apiKey.id;
    });
    keys.value.splice(index, 1);
    if (created.value !== null && created.value.api_key.id === apiKey.id) {
        created.value = null;
    }
}

function formatDate(value) {
    return new Date(value).toLocaleDateString(locale.value);
}

function selectKey() {
    keyInput.value.select();
}

//navigator.clipboard only exists over https, and the server may be opened over http
function copyKey() {
    keyInput.value.select();
    isCopied.value = document.execCommand('copy');
}
</script>
