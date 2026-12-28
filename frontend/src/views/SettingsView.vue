<template>
    <section class="page settings-view container-xxl">
        <PageHeader :title="t('radio.settings.title')" />
        <div ref="layout" class="layout">
            <nav class="menu" :aria-label="t('radio.settings.menuAria')">
                <button
                    v-for="section in systemSections"
                    :key="section.name"
                    type="button"
                    :class="{ activated: isOverview && section.name === activeName }"
                    :aria-current="isOverview && section.name === activeName ? 'true' : null"
                    @click="openSection(section.name)"
                >
                    {{ section.menuTitle }}
                    <span v-if="countChanges(section) > 0" class="changes">*{{ countChanges(section) }}</span>
                </button>
                <hr v-if="canManageSettings" />
                <RouterLink v-if="auth.can('users.manage')" :to="{ name: 'users' }" :class="{ activated: isUsersPage }">
                    {{ t('app.users.title') }}
                </RouterLink>
                <RouterLink
                    v-if="auth.can('library.view')"
                    :to="{ name: 'duplicates' }"
                    :class="{ activated: route.name === 'duplicates' }"
                >
                    {{ t('radio.settings.duplicates') }}
                </RouterLink>
                <RouterLink
                    v-if="auth.can('users.manage')"
                    :to="{ name: 'works' }"
                    :class="{ activated: route.name === 'works' }"
                >
                    {{ t('radio.settings.works') }}
                </RouterLink>
                <RouterLink
                    v-if="auth.can('users.manage')"
                    :to="{ name: 'logs' }"
                    :class="{ activated: route.name === 'logs' }"
                >
                    {{ t('radio.settings.logs') }}
                </RouterLink>
                <template v-if="moduleSections.length > 0">
                    <hr />
                    <p class="menu-heading">
                        <i class="fa-solid fa-plug" aria-hidden="true"></i>
                        {{ t('radio.settings.modules') }}
                    </p>
                    <div role="group" :aria-label="t('radio.settings.modules')">
                        <button
                            v-for="section in moduleSections"
                            :key="section.name"
                            type="button"
                            :class="{ activated: isOverview && section.name === activeName }"
                            :aria-current="isOverview && section.name === activeName ? 'true' : null"
                            @click="openSection(section.name)"
                        >
                            {{ section.menuTitle }}
                            <span v-if="countChanges(section) > 0" class="changes">*{{ countChanges(section) }}</span>
                        </button>
                    </div>
                </template>
            </nav>

            <RouterView v-if="!isOverview" class="content" />
            <div v-else class="content">
                <StateMessage v-if="!canManageSettings" :text="t('radio.settings.noPermission')" />
                <StateMessage v-else-if="hasLoadFailed" can-retry @retry="load" />
                <AppLoading v-else-if="store.modules === null" />
                <template v-else-if="activeSection !== null">
                    <AppSheet
                        :key="activeSection.name"
                        :title="activeSection.title"
                        icon="sliders"
                        :note="activeSection.note"
                        :intro="activeSection.intro"
                    >
                        <template v-if="activeSection.module !== null" #head>
                            <div class="dms-input-wrapper-toggle inline">
                                <input
                                    type="checkbox"
                                    class="dms-input switch"
                                    role="switch"
                                    :title="t('app.modules.enabled')"
                                    :aria-label="t('app.modules.enabled')"
                                    :checked="activeSection.module.is_enabled"
                                    :aria-checked="String(activeSection.module.is_enabled)"
                                    :data-text="activeSection.module.is_enabled ? t('actions.yes') : t('actions.no')"
                                    :disabled="isSwitching"
                                    @change="switchModule(activeSection.module, $event.target.checked)"
                                >
                            </div>
                        </template>
                        <div v-if="activeSection.module !== null" class="body module-info">
                            <div class="module-tags">
                                <span class="lcd-tag">{{ t('radio.settings.type.' + activeSection.module.type) }}</span>
                                <span
                                    v-for="tag in capabilityTags(activeSection.module)"
                                    :key="tag"
                                    class="lcd-tag dim"
                                >
                                    {{ tag }}
                                </span>
                            </div>
                            <p class="default">
                                <span>
                                    {{ t('radio.settings.stateLabel') }}:
                                    {{ t('radio.settings.state.' + activeSection.module.state) }}
                                </span>
                                <span v-if="activeSection.module.version !== null">
                                    {{ t('radio.settings.version', { version: activeSection.module.version }) }}
                                </span>
                                <span>
                                    {{ t('radio.settings.priority', { priority: activeSection.module.priority }) }}
                                </span>
                            </p>
                            <p v-if="activeSection.module.error !== null" class="default bad">
                                {{ activeSection.module.error }}
                            </p>
                            <p v-if="activeSection.logFile !== null && auth.can('users.manage')" class="default">
                                <RouterLink :to="{ name: 'logs', query: { file: activeSection.logFile } }">
                                    {{ t('radio.settings.viewLog') }}
                                </RouterLink>
                            </p>
                        </div>

                        <Form
                            :key="'form-' + activeSection.name"
                            class="body"
                            @submit="save(activeSection)"
                            @invalid-submit="onInvalidSubmit"
                        >
                            <ModuleSettingsForm
                                :definitions="activeSection.definitions"
                                :model-value="drafts[activeSection.name]"
                                :module-name="activeSection.name"
                                @update:model-value="drafts[activeSection.name] = $event"
                            />
                            <p v-if="message !== ''" class="message" aria-live="polite">{{ message }}</p>
                            <SaveBar
                                :text="saveBarText(activeSection)"
                                :is-lit="countChanges(activeSection) > 0"
                                :is-saving="isSaving"
                                :save-text="t('radio.settings.save')"
                            />
                        </Form>
                        <div v-if="activeSection.module === null" class="body retag">
                            <p class="default">{{ t('radio.settings.retag.text') }}</p>
                            <button
                                type="button"
                                class="btn btn-secondary"
                                :class="{ loading: isRetagging }"
                                :disabled="isRetagging"
                                @click="sendRetag"
                            >
                                <i class="fa-solid fa-tags" aria-hidden="true"></i>
                                {{ t('radio.settings.retag.button') }}
                            </button>
                        </div>
                        <div v-if="activeSection.module === null" class="body retag">
                            <p class="default">{{ t('radio.settings.cleaner.text') }}</p>
                            <button
                                type="button"
                                class="btn btn-secondary"
                                :class="{ loading: isCleaning }"
                                :disabled="isCleaning"
                                @click="sendCleaner"
                            >
                                <i class="fa-solid fa-broom" aria-hidden="true"></i>
                                {{ t('radio.settings.cleaner.button') }}
                            </button>
                        </div>
                    </AppSheet>
                    <ExternalAccounts
                        v-if="activeSection.module !== null"
                        :key="'accounts-' + activeSection.name"
                        scope="server"
                        :module-name="activeSection.name"
                    />
                    <ModuleDevices
                        v-if="hasDevices(activeSection)"
                        :key="'devices-' + activeSection.name"
                        :module-name="activeSection.name"
                        :device-fields="activeSection.module.device_fields"
                    />
                </template>
                <StateMessage v-else :text="t('radio.settings.noModules')" />
            </div>
        </div>
    </section>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import { Form } from 'vee-validate';
import AppLoading from '../components/AppLoading.vue';
import AppSheet from '../components/AppSheet.vue';
import ExternalAccounts from '../components/ExternalAccounts.vue';
import ModuleDevices from '../components/ModuleDevices.vue';
import ModuleSettingsForm from '../components/ModuleSettingsForm.vue';
import SaveBar from '../components/SaveBar.vue';
import { retagSongs } from '../api/songs.js';
import { runCleaner } from '../api/works.js';
import { moduleLabel, textOr } from '../i18n.js';
import { useAuthStore } from '../stores/auth.js';
import { useModulesStore } from '../stores/modules.js';
import { useToastStore } from '../stores/toasts.js';
import PageHeader from '../components/PageHeader.vue';
import StateMessage from '../components/StateMessage.vue';

//The settings page: the system settings and the ones of every module, from QUERY /modules/list and the settings table,
//saved with POST /settings/save; beside them the users and the logs
const CORE_NAME = 'core';

//Every module logs to a file of its own, <name>.log
const LOG_SUFFIX = '.log';

//The part of the window under which the top of the content counts as out of sight: below the menu, on a narrow screen
const CONTENT_SIGHT_SHARE = 0.5;

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const store = useModulesStore();
const auth = useAuthStore();
const toasts = useToastStore();
//The values being edited by section name: {[sectionName]: {[fullKey]: value}}
const drafts = reactive({});
const activeName = ref(CORE_NAME);
//The modules did not load: only the retry key shows, the toast said what failed
const hasLoadFailed = ref(false);
//What the form says under it when its rules fail
const message = ref('');
const isSaving = ref(false);
const isSwitching = ref(false);
//The button that writes the files of every song again is waiting for the answer
const isRetagging = ref(false);
//The button that asks for a pass of the cleaner is waiting for the answer
const isCleaning = ref(false);

//The menu and the content, beside each other or the content under the menu
const layout = ref(null);

const isOverview = computed(function () {
    return route.name === 'settings';
});

//The pages of the users list and of its editor
const isUsersPage = computed(function () {
    return ['users', 'user-new', 'user-edit'].includes(route.name);
});

//The settings of the system and of the modules, with their accounts and speakers, are for who manages the settings; each
//page of the menu asks for a permission of its own
const canManageSettings = computed(function () {
    return auth.can('settings.manage');
});

//What the form shows when the table has no value: the default, or the empty value of the type
function emptyValue(definition) {
    if (definition.default !== null && definition.default !== undefined) {
        return definition.default;
    }
    if (definition.type === 'bool') {
        return false;
    }
    if (definition.type === 'list' || definition.type === 'multiselect') {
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

const sections = computed(function () {
    const list = [];
    if (!canManageSettings.value || store.modules === null) {
        return list;
    }
    const coreDefinitions = store.listCoreDefinitions();
    list.push({
        name: CORE_NAME,
        menuTitle: t('radio.settings.core'),
        title: t('radio.settings.core'),
        intro: t('radio.settings.coreIntro'),
        note: null,
        module: null,
        logFile: null,
        definitions: coreDefinitions
    });
    for (const module of store.modules) {
        const definitions = store.listModuleDefinitions(module.name);
        list.push({
            name: module.name,
            menuTitle: moduleLabel(module.name),
            title: moduleLabel(module.name),
            intro: textOr(module.name + '.intro', null),
            note: t('radio.settings.state.' + module.state),
            module: module,
            logFile: module.name + LOG_SUFFIX,
            definitions: definitions
        });
    }
    return list;
});

//The system settings, the first button of the menu
const systemSections = computed(function () {
    const list = [];
    for (const section of sections.value) {
        if (section.module === null) {
            list.push(section);
        }
    }
    return list;
});

//The modules, the plugins at the bottom of the menu, in the order they come
const moduleSections = computed(function () {
    const list = [];
    for (const section of sections.value) {
        if (section.module !== null) {
            list.push(section);
        }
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

//What a module does, a tag each: its capabilities, the download one with the types of source it takes, and whether it
//uses accounts or takes API keys
function capabilityTags(module) {
    const tags = [];
    for (const capability of module.capabilities) {
        let tag = t('radio.settings.capability.' + capability);
        if (capability === 'download_source' && module.source_types.length > 0) {
            tag = tag + ' (' + module.source_types.join(', ') + ')';
        }
        tags.push(tag);
    }
    if (module.has_accounts) {
        tags.push(t('radio.settings.capability.accounts'));
    }
    if (module.accepts_api_keys) {
        tags.push(t('radio.settings.capability.api_keys'));
    }
    return tags;
}

//Only a module that plays on speakers shows the speakers
function hasDevices(section) {
    if (section.module === null) {
        return false;
    }
    return section.module.capabilities.includes('output');
}

function openSection(name) {
    activeName.value = name;
    message.value = '';
    if (!isOverview.value) {
        router.push({ name: 'settings' });
    }
    showContent();
}

//The pages of the menu, the users, the duplicates, the works and the logs, are shown as the sections are
watch(function () {
    return route.name;
}, showContent);

//What the menu opened is brought into sight when its top is out of it: under the menu, on a narrow screen. Beside the
//menu it is already in sight, and nothing moves
async function showContent() {
    await nextTick();
    if (layout.value === null) {
        return;
    }
    const content = layout.value.querySelector(':scope > .content');
    if (content === null) {
        return;
    }
    const top = content.getBoundingClientRect().top;
    if (top > window.innerHeight * CONTENT_SIGHT_SHARE || top < 0) {
        content.scrollIntoView({ block: 'start', behavior: 'smooth' });
    }
}

async function load() {
    if (!canManageSettings.value) {
        return;
    }
    hasLoadFailed.value = false;
    try {
        await store.loadModules();
    } catch (error) {
        hasLoadFailed.value = true;
        toasts.showError(error);
        return;
    }
    for (const section of sections.value) {
        resetDraft(section);
    }
}

//The switch of a module: it starts or stops at once, apart from the settings form
async function switchModule(module, isEnabled) {
    isSwitching.value = true;
    try {
        await store.switchModule(module.name, isEnabled);
    } catch (error) {
        toasts.showError(error);
    } finally {
        isSwitching.value = false;
    }
}

//Writes the files of every song again: 202 {queued}; the songs change one by one, as the ws says
async function sendRetag() {
    isRetagging.value = true;
    try {
        const answer = await retagSongs();
        toasts.showSuccess(t('radio.settings.retag.queued', { count: answer.queued }, answer.queued));
    } catch (error) {
        toasts.showError(error);
    } finally {
        isRetagging.value = false;
    }
}

async function sendCleaner() {
    isCleaning.value = true;
    try {
        const answer = await runCleaner();
        toasts.showSuccess(t(answer.started ? 'radio.settings.cleaner.started' : 'radio.settings.cleaner.running'));
    } catch (error) {
        toasts.showError(error);
    } finally {
        isCleaning.value = false;
    }
}

async function save(section) {
    const changes = changesOf(section);
    message.value = '';
    if (Object.keys(changes).length === 0) {
        return;
    }
    isSaving.value = true;
    try {
        await store.saveValues(changes);
        resetDraft(section);
        toasts.showSuccess(t('radio.settings.saved'));
    } catch (error) {
        toasts.showError(error);
    } finally {
        isSaving.value = false;
    }
}

function onInvalidSubmit() {
    message.value = t('radio.settings.invalid');
}

onMounted(load);
</script>
