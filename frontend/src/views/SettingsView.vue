<template>
    <section class="page settings-view container-xxl">
        <div class="header">
            <h1 class="title">{{ t('radio.settings.title') }}</h1>
        </div>
        <div class="layout">
            <nav class="menu" :aria-label="t('radio.settings.menuAria')">
                <button
                    v-for="section in sections"
                    :key="section.name"
                    type="button"
                    :class="{ activated: isOverview && section.name === activeName }"
                    :aria-current="isOverview && section.name === activeName ? 'true' : null"
                    @click="openSection(section.name)"
                >
                    {{ section.menuTitle }}
                    <span v-if="countChanges(section) > 0" class="changes">*{{ countChanges(section) }}</span>
                </button>
                <hr />
                <RouterLink v-if="auth.can('users.manage')" :to="{ name: 'users' }" :class="{ activated: isUsersPage }">
                    {{ t('app.users.title') }}
                </RouterLink>
                <RouterLink :to="{ name: 'logs' }" :class="{ activated: route.name === 'logs' }">
                    {{ t('radio.settings.logs') }}
                </RouterLink>
            </nav>

            <RouterView v-if="!isOverview" class="content" />
            <div v-else class="content">
                <p v-if="loadError !== null" class="message error">
                    {{ getApiErrorText(loadError) }}
                    <button type="button" class="btn btn-primary" @click="load">{{ t('app.retry') }}</button>
                </p>
                <p v-else-if="store.modules === null" class="message">{{ t('radio.settings.loading') }}</p>
                <template v-else-if="activeSection !== null">
                    <AppSheet
                        :key="activeSection.name"
                        :title="activeSection.title"
                        icon="sliders"
                        :note="activeSection.note"
                        :intro="activeSection.intro"
                    >
                        <div v-if="activeSection.module !== null" class="body module-info">
                            <p class="default">
                                <span>{{ t('radio.settings.stateLabel') }}: {{ t('radio.settings.state.' + activeSection.module.state) }}</span>
                                <span v-if="activeSection.module.version !== null">{{ t('radio.settings.version', { version: activeSection.module.version }) }}</span>
                            </p>
                            <p v-if="activeSection.module.error !== null" class="default bad">{{ activeSection.module.error }}</p>
                            <p class="default" :class="{ bad: activeSection.module.problems_24h.errors > 0 }">
                                <span>
                                    {{ t('radio.settings.problems', activeSection.module.problems_24h) }}
                                </span>
                                <RouterLink
                                    v-if="activeSection.logFile !== null"
                                    :to="{ name: 'logs', query: { file: activeSection.logFile } }"
                                >
                                    {{ t('radio.settings.viewLog') }}
                                </RouterLink>
                            </p>
                            <p v-if="activeSection.module.capabilities.length > 0" class="default">
                                {{ t('radio.settings.capabilities') }}: {{ capabilitiesText(activeSection.module) }}
                            </p>
                        </div>

                        <Form :key="'form-' + activeSection.name" class="body" @submit="save(activeSection)" @invalid-submit="onInvalidSubmit">
                            <ModuleSettingsForm
                                :definitions="activeSection.definitions"
                                :model-value="drafts[activeSection.name]"
                                :translations="activeSection.translations"
                                :module-name="activeSection.name"
                                @update:model-value="drafts[activeSection.name] = $event"
                            />
                            <ul v-if="activeSection.secrets.length > 0" class="secrets">
                                <li v-for="secret in activeSection.secrets" :key="secret.key">
                                    <strong>{{ secret.label }}:</strong>
                                    {{ store.isSecretSet(secret.key) ? t('radio.settings.secretSet') : t('radio.settings.secretUnset') }}
                                </li>
                            </ul>
                            <p v-if="saveError !== null" class="message error">{{ getApiErrorText(saveError) }}</p>
                            <p v-else-if="message !== ''" class="message" aria-live="polite">{{ message }}</p>
                            <SaveBar
                                :text="saveBarText(activeSection)"
                                :is-lit="countChanges(activeSection) > 0"
                                :is-saving="isSaving"
                                :save-text="t('radio.settings.save')"
                            />
                        </Form>
                    </AppSheet>
                </template>
                <p v-else class="message">{{ t('radio.settings.noModules') }}</p>
            </div>
        </div>
    </section>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import { Form } from 'vee-validate';
import AppSheet from '../components/AppSheet.vue';
import ModuleSettingsForm from '../components/ModuleSettingsForm.vue';
import SaveBar from '../components/SaveBar.vue';
import { getApiErrorText } from '../errorTexts.js';
import { useAuthStore } from '../stores/auth.js';
import { useModulesStore } from '../stores/modules.js';

//The settings page: the core settings and the ones of every module, from QUERY /modules/list and /modules/core, saved
//with POST /settings/save; beside them the users and the logs
const CORE_NAME = 'core';

const { t, locale } = useI18n();
const route = useRoute();
const router = useRouter();
const store = useModulesStore();
const auth = useAuthStore();
//The values being edited by section name: {[sectionName]: {[fullKey]: value}}
const drafts = reactive({});
const activeName = ref(CORE_NAME);
const loadError = ref(null);
const saveError = ref(null);
const message = ref('');
const isSaving = ref(false);

const isOverview = computed(function () {
    return route.name === 'settings';
});

//The pages of the users list and of its editor
const isUsersPage = computed(function () {
    return ['users', 'user-new', 'user-edit'].includes(route.name);
});

//Text of the current language, then English, then whatever language the module has
function textOf(translations, key) {
    const languages = [translations?.[locale.value], translations?.en, ...Object.values(translations ?? {})];
    for (const language of languages) {
        if (language !== undefined && language !== null && language[key] !== undefined) {
            return language[key];
        }
    }
    return null;
}

function localKey(key) {
    return key.replace(/^modules\.[^.]+\./, '');
}

//What the form shows when the table has no value: the default, or the empty value of the type
function emptyValue(definition) {
    if (definition.default !== null && definition.default !== undefined) {
        return definition.default;
    }
    if (definition.type === 'bool') {
        return false;
    }
    if (definition.type === 'list') {
        return [];
    }
    return null;
}

function baselineOf(definitions) {
    const saved = store.valuesOf(definitions);
    const values = {};
    for (const definition of definitions) {
        values[definition.key] = saved[definition.key] !== undefined ? saved[definition.key] : emptyValue(definition);
    }
    return values;
}

function secretsOf(definitions, translations) {
    const secrets = [];
    for (const definition of definitions) {
        if (definition.secret) {
            const label = textOf(translations, 'settings.' + localKey(definition.key) + '.label');
            secrets.push({ key: definition.key, label: label ?? localKey(definition.key) });
        }
    }
    return secrets;
}

const sections = computed(function () {
    const list = [];
    if (store.core !== null) {
        const definitions = store.core.settings;
        list.push({
            name: CORE_NAME,
            menuTitle: t('radio.settings.core'),
            title: t('radio.settings.core'),
            intro: t('radio.settings.coreIntro'),
            note: null,
            module: null,
            logFile: null,
            definitions: definitions,
            translations: store.core.translations,
            secrets: secretsOf(definitions, store.core.translations)
        });
    }
    for (const module of store.modules ?? []) {
        const definitions = [];
        const translations = {};
        for (const [language, texts] of Object.entries(module.translations ?? {})) {
            translations[language] = { ...texts };
        }
        //Every module can be switched on and off; the backend adds this setting itself, the manifest does not have it
        if (module.version !== null) {
            definitions.push({ key: 'modules.' + module.name + '.enabled', type: 'bool', default: true, secret: false, minimum: null, maximum: null, choices: null });
            for (const language of Object.keys(translations)) {
                translations[language]['settings.enabled.label'] = t('radio.settings.enabled');
            }
            if (Object.keys(translations).length === 0) {
                translations[locale.value] = { 'settings.enabled.label': t('radio.settings.enabled') };
            }
        }
        definitions.push(...module.settings);
        const name = textOf(module.translations, 'module.name') ?? module.name;
        list.push({
            name: module.name,
            menuTitle: name,
            title: name,
            intro: textOf(module.translations, 'module.description'),
            note: t('radio.settings.state.' + module.state),
            module: module,
            logFile: module.name + '.log',
            definitions: definitions,
            translations: translations,
            secrets: secretsOf(module.settings, module.translations)
        });
    }
    return list;
});

const activeSection = computed(function () {
    for (const section of sections.value) {
        if (section.name === activeName.value) {
            return section;
        }
    }
    return sections.value.length > 0 ? sections.value[0] : null;
});

//A section with no draft yet starts as the table has it
function resetDraft(section) {
    drafts[section.name] = baselineOf(section.definitions);
}

//What differs from the table: {fullKey: value}. A secret nobody typed in stays as it is
function changesOf(section) {
    const baseline = baselineOf(section.definitions);
    const draft = drafts[section.name] ?? baseline;
    const changes = {};
    for (const definition of section.definitions) {
        const value = draft[definition.key] ?? null;
        if (definition.secret) {
            if (value !== null && value !== '') {
                changes[definition.key] = value;
            }
        } else if (JSON.stringify(value) !== JSON.stringify(baseline[definition.key] ?? null)) {
            changes[definition.key] = value;
        }
    }
    return changes;
}

function countChanges(section) {
    return Object.keys(changesOf(section)).length;
}

function saveBarText(section) {
    const count = countChanges(section);
    return count === 0 ? t('radio.settings.unchanged') : t('radio.settings.changed', { count: count });
}

function capabilitiesText(module) {
    const names = [];
    for (const capability of module.capabilities) {
        names.push(capability.kind + ': ' + capability.name);
    }
    return names.join(', ');
}

function openSection(name) {
    activeName.value = name;
    saveError.value = null;
    message.value = '';
    if (!isOverview.value) {
        router.push({ name: 'settings' });
    }
}

async function load() {
    loadError.value = null;
    try {
        await store.loadModules();
    } catch (error) {
        loadError.value = error;
        return;
    }
    for (const section of sections.value) {
        resetDraft(section);
    }
}

async function save(section) {
    const changes = changesOf(section);
    saveError.value = null;
    message.value = '';
    if (Object.keys(changes).length === 0) {
        return;
    }
    isSaving.value = true;
    try {
        await store.saveValues(changes);
        resetDraft(section);
        message.value = t('radio.settings.saved');
    } catch (error) {
        saveError.value = error;
    } finally {
        isSaving.value = false;
    }
}

function onInvalidSubmit() {
    saveError.value = null;
    message.value = t('radio.settings.invalid');
}

onMounted(load);
</script>
