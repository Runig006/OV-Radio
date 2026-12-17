<template>
    <AppSheet class="api-keys" :title="t('app.profile.keys.title')" icon="note" :intro="t('app.profile.keys.hint')">
        <div class="body">
            <p v-if="errorText !== null" class="notice">
                <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                <span>{{ errorText }}</span>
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
                        <span v-if="keyModules.length > 0" class="key-modules">
                            <span
                                v-for="module in keyModules"
                                :key="module.name"
                                class="key-module dms-input-wrapper-toggle inline"
                                :class="{ 'is-off': module.state !== 'loaded' }"
                                :title="module.state !== 'loaded' ? t('apiKeys.moduleOff') : null"
                            >
                                <input
                                    type="checkbox"
                                    class="dms-input switch"
                                    role="switch"
                                    :aria-label="t('apiKeys.opens', { module: moduleLabel(module.name) })"
                                    :checked="opensModule(apiKey, module.name)"
                                    :aria-checked="String(opensModule(apiKey, module.name))"
                                    :data-text="opensModule(apiKey, module.name) ? t('actions.yes') : t('actions.no')"
                                    :disabled="savingKeyId === apiKey.id"
                                    @change="switchKeyModule(apiKey, module.name, $event.target.checked)"
                                >
                                <span class="key-module-name">{{ moduleLabel(module.name) }}</span>
                            </span>
                        </span>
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
            <InfiniteScroll
                :disabled="!listings.hasMore(OWN_API_KEYS_KEY) || listing.error !== null"
                :loading="listing.isLoading"
                @load-more="listings.loadMore(OWN_API_KEYS_KEY)"
            />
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
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from './AppSheet.vue';
import InfiniteScroll from './InfiniteScroll.vue';
import { useAuthStore } from '../stores/auth.js';
import { useApiKeysStore } from '../stores/library.js';
import { useListingsStore } from '../stores/listings.js';
import { createApiKey } from '../api/apiKeys.js';
import { getModules } from '../api/modules.js';
import { getApiErrorText } from '../errorTexts.js';
//The listing of the keys of the logged in user
const OWN_API_KEYS_KEY = 'own-api-keys';

const { t, te, locale } = useI18n();
const auth = useAuthStore();
const listings = useListingsStore();
const keysStore = useApiKeysStore();
const created = ref(null);
const newName = ref('');
const isCopied = ref(false);
const isCreating = ref(false);
const errorMessage = ref(null);
const keyInput = ref(null);
//The modules that take API keys: each key has a switch for each one
const keyModules = ref([]);
//The key whose modules are being saved
const savingKeyId = ref(null);

const listing = computed(function () {
    return listings.of(OWN_API_KEYS_KEY);
});
const isLoaded = computed(function () {
    return listing.value.total !== null;
});
//The keys of the listing, by name
const keys = computed(function () {
    return listings.rowsOf(OWN_API_KEYS_KEY);
});
//What failed: a key that was not saved or deleted, or the listing that did not load
const errorText = computed(function () {
    if (errorMessage.value !== null) {
        return errorMessage.value;
    }
    if (listing.value.error !== null) {
        return getApiErrorText(listing.value.error);
    }
    return null;
});

onMounted(function () {
    loadKeyModules();
    listings.open(OWN_API_KEYS_KEY, 'api-keys', {
        filters: {
            user_id: auth.user.id
        },
        sort: 'name'
    });
});

onBeforeUnmount(function () {
    listings.close(OWN_API_KEYS_KEY);
});

//Any name: one key per player or tool, so each one can be deleted on its own
async function createKey() {
    const name = newName.value.trim();
    if (name === '') {
        return;
    }
    errorMessage.value = null;
    isCreating.value = true;
    try {
        //The server makes the key and answers it only now
        const answer = await createApiKey(auth.user.id, name);
        created.value = { api_key: keysStore.put(answer.api_key), key: answer.key };
        isCopied.value = false;
        newName.value = '';
        await listings.refresh(OWN_API_KEYS_KEY);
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
        await keysStore.remove([apiKey.id]);
        await listings.refresh(OWN_API_KEYS_KEY);
    } catch (error) {
        errorMessage.value = getApiErrorText(error);
        return;
    }
    if (created.value !== null && created.value.api_key.id === apiKey.id) {
        created.value = null;
    }
}

async function loadKeyModules() {
    try {
        const modules = await getModules();
        const found = [];
        for (const module of modules) {
            if (module.accepts_api_keys) {
                found.push(module);
            }
        }
        keyModules.value = found;
    } catch (error) {
        errorMessage.value = getApiErrorText(error);
    }
}

function opensModule(apiKey, moduleName) {
    return (apiKey.modules ?? []).includes(moduleName);
}

//The name the texts give the module, or the module name itself
function moduleLabel(moduleName) {
    return te('apiKeys.modules.' + moduleName) ? t('apiKeys.modules.' + moduleName) : moduleName;
}

//A key opens a module only once its switch is on, also a module that is off now: it opens it when it starts
async function switchKeyModule(apiKey, moduleName, isOn) {
    const modules = [];
    for (const name of apiKey.modules ?? []) {
        if (name !== moduleName) {
            modules.push(name);
        }
    }
    if (isOn) {
        modules.push(moduleName);
    }
    errorMessage.value = null;
    savingKeyId.value = apiKey.id;
    try {
        await keysStore.save([{ id: apiKey.id, modules: modules }]);
    } catch (error) {
        errorMessage.value = getApiErrorText(error);
    } finally {
        savingKeyId.value = null;
    }
}

//The API sends UTC without a zone mark: without it the browser would read it as local time
function formatDate(value) {
    const zoned = /(Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z';
    return new Date(zoned).toLocaleDateString(locale.value);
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
