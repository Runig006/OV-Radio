<template>
    <AppSheet v-if="visibleTypes.length > 0" class="external-accounts" :title="title" icon="note" :intro="intro">
        <div class="body">
            <section v-for="type in visibleTypes" :key="type.name" class="account-type">
                <h3 class="account-name">{{ typeName(type) }}</h3>
                <p v-if="typeHelp(type) !== ''" class="account-help">{{ typeHelp(type) }}</p>
                <p class="account-state" :class="'is-' + stateOf(type)">
                    <span class="lcd-tag" :class="{ dim: stateOf(type) === 'none' }">{{ t('accounts.states.' + stateOf(type)) }}</span>
                    <span v-if="stateOf(type) === 'expired'">{{ t('accounts.expiredHint') }}</span>
                </p>
                <FoldedText v-if="lastErrorOf(type) !== null" class="error" :text="lastErrorOf(type)" />
                <Form :key="'form-' + type.name" class="account-form" @submit="connect(type)">
                    <ModuleSettingsForm
                        :definitions="definitionsOf(type)"
                        :model-value="drafts[type.name]"
                        :module-name="type.module"
                        :group="'accounts.' + type.name + '.fields'"
                        :name-prefix="type.name + '_'"
                        @update:model-value="drafts[type.name] = $event"
                    />
                    <div class="account-actions">
                        <button
                            type="submit"
                            class="btn btn-primary"
                            :class="{ loading: busyName === type.name }"
                            :disabled="busyName !== null || !isFilled(type)"
                        >
                            {{ accountOf(type) === undefined ? t('accounts.connect') : t('accounts.replace') }}
                        </button>
                        <button
                            v-if="accountOf(type) !== undefined"
                            type="button"
                            class="btn btn-danger"
                            :disabled="busyName !== null"
                            @click="askDisconnect(type)"
                        >
                            {{ t('accounts.disconnect') }}
                        </button>
                    </div>
                </Form>
            </section>
        </div>

        <AppDialog v-model="isDisconnectOpen" :title="t('accounts.disconnectTitle', { name: pendingName })">
            <p>{{ t('accounts.disconnectText') }}</p>
            <template #actions>
                <button type="button" class="btn btn-secondary" @click="isDisconnectOpen = false">
                    {{ t('accounts.cancel') }}
                </button>
                <button
                    type="button"
                    class="btn btn-danger"
                    :class="{ loading: busyName !== null }"
                    :disabled="busyName !== null"
                    @click="confirmDisconnect"
                >
                    {{ t('accounts.disconnect') }}
                </button>
            </template>
        </AppDialog>
    </AppSheet>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { Form } from 'vee-validate';
import AppDialog from './AppDialog.vue';
import AppSheet from './AppSheet.vue';
import FoldedText from './FoldedText.vue';
import ModuleSettingsForm from './ModuleSettingsForm.vue';
import { connectAccount, disconnectAccount } from '../api/accounts.js';
import { textOr } from '../i18n.js';
import { useAccountsStore } from '../stores/accounts.js';
import { useToastStore } from '../stores/toasts.js';

//The external accounts of a scope, one block for each account type of the running modules that has it: its name and help, its
//state, a form drawn from its fields, and the keys to connect (or replace) and disconnect. Used twice: in the profile, with
//scope 'user', and in the settings of a module, with scope 'server' and the name of the module. The texts of a type are in the
//locales of its module at accounts.<name>: name, help and fields.<key>.label and help
const props = defineProps({
    scope: { type: String, required: true },
    //Only the types of this module; all of them when it is empty
    moduleName: { type: String, default: '' }
});

const { t } = useI18n();
const accounts = useAccountsStore();
const toasts = useToastStore();
//What is typed in the form of each type: {[typeName]: {[key]: value}}; empty after it connects
const drafts = reactive({});
//The type whose call is waiting for the answer
const busyName = ref(null);
//The type that is asked to disconnect, and its dialog
const pending = ref(null);
const isDisconnectOpen = ref(false);

//The accounts are read by the screens that show them, and again at every change the backend announces
onMounted(accounts.start);
onBeforeUnmount(accounts.stop);

const visibleTypes = computed(function () {
    const found = [];
    for (const type of accounts.types) {
        if (!type.scopes.includes(props.scope)) {
            continue;
        }
        if (props.moduleName !== '' && type.module !== props.moduleName) {
            continue;
        }
        found.push(type);
    }
    return found;
});

const title = computed(function () {
    return t('accounts.' + props.scope + 'Title');
});

const intro = computed(function () {
    return t('accounts.' + props.scope + 'Intro');
});

const pendingName = computed(function () {
    if (pending.value === null) {
        return '';
    }
    return typeName(pending.value);
});

function typeName(type) {
    return textOr(type.module + '.accounts.' + type.name + '.name', type.name);
}

function typeHelp(type) {
    return textOr(type.module + '.accounts.' + type.name + '.help', '');
}

function accountOf(type) {
    let list = accounts.own;
    if (props.scope === 'server') {
        list = accounts.server;
    }
    for (const account of list) {
        if (account.name === type.name) {
            return account;
        }
    }
    return undefined;
}

//none (not connected), connected or expired
function stateOf(type) {
    const account = accountOf(type);
    if (account === undefined) {
        return 'none';
    }
    return account.status;
}

//Why the account is dead, or why its last renew failed
function lastErrorOf(type) {
    const account = accountOf(type);
    if (account === undefined || account.last_error === null) {
        return null;
    }
    return account.last_error;
}

//The fields of a type as the form of the settings draws them; a secret never says it is set, it is never shown again
function definitionsOf(type) {
    const definitions = [];
    for (const field of type.fields) {
        let fieldType = field.type;
        if (fieldType === 'secret') {
            fieldType = 'string';
        }
        definitions.push({
            key: field.key,
            type: fieldType,
            default: field.default ?? null,
            required: field.required === true,
            secret: field.type === 'secret',
            isSet: false,
            multiline: field.multiline === true,
            savedAt: null,
            minimum: field.minimum ?? null,
            maximum: field.maximum ?? null,
            choices: field.choices ?? null
        });
    }
    return definitions;
}

//A secret has no rule of the form, so the keys wait until the fields that are required have something
function isFilled(type) {
    const draft = drafts[type.name] ?? {};
    for (const field of type.fields) {
        const value = draft[field.key];
        if (field.required === true && (value === null || value === undefined || value === '')) {
            return false;
        }
    }
    return true;
}

function valuesOf(type) {
    const draft = drafts[type.name] ?? {};
    const values = {};
    for (const field of type.fields) {
        values[field.key] = draft[field.key] ?? null;
    }
    return values;
}

async function connect(type) {
    busyName.value = type.name;
    try {
        await connectAccount(type.name, props.scope, valuesOf(type));
        drafts[type.name] = {};
        await accounts.load();
    } catch (error) {
        toasts.showError(error);
    } finally {
        busyName.value = null;
    }
}

function askDisconnect(type) {
    pending.value = type;
    isDisconnectOpen.value = true;
}

async function confirmDisconnect() {
    busyName.value = pending.value.name;
    try {
        await disconnectAccount(pending.value.name, props.scope);
        isDisconnectOpen.value = false;
        await accounts.load();
    } catch (error) {
        toasts.showError(error);
    } finally {
        busyName.value = null;
    }
}
</script>
