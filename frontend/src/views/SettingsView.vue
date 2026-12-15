<template>
    <section class="page settings-view container-xxl">
        <div class="header">
            <h1 class="title">{{ t('app.settings.title') }}</h1>
        </div>
        <p v-if="isForm && loadError !== null" class="message error">
            {{ getApiErrorText(loadError) }}
        </p>
        <div v-else class="layout">
            <nav class="menu" :aria-label="t('app.settings.menu')">
                <button
                    v-for="section in sections"
                    :key="section.name"
                    type="button"
                    :class="{ activated: isActiveSection(section.name) }"
                    :aria-current="isActiveSection(section.name) ? 'true' : null"
                    @click="openSection(section.name)"
                >
                    {{ t('app.settings.sections.' + section.name) }}
                    <span v-if="countChanged(section) > 0" class="changes">*{{ countChanged(section) }}</span>
                </button>
                <hr>
                <RouterLink
                    v-if="auth.can('users.manage')"
                    :to="{ name: 'users' }"
                    :class="{ activated: isUsers }"
                >
                    {{ t('app.users.title') }}
                </RouterLink>
                <RouterLink
                    v-if="auth.can('downloads.manage')"
                    :to="{ name: 'jobs' }"
                    :class="{ activated: isJobs }"
                >
                    {{ t('app.jobs.title') }}
                </RouterLink>
                <RouterLink
                    v-if="auth.can('library.manage')"
                    :to="{ name: 'library-maintenance' }"
                    :class="{ activated: isLibrary }"
                >
                    {{ t('app.libraryMaintenance.link') }}
                </RouterLink>
                <RouterLink :to="{ name: 'logs' }" :class="{ activated: isLogs }">
                    {{ t('app.logs.title') }}
                </RouterLink>
            </nav>
            <RouterView v-if="!isForm" class="content" />
            <Form
                v-else
                ref="form"
                class="content"
                @submit="submit"
                @invalid-submit="onInvalidSubmit"
            >
                <div
                    v-for="section in sections"
                    v-show="section.name === activeSection"
                    :key="section.name"
                    class="section"
                >
                    <AppSheet
                        v-for="sheet in section.sheets"
                        :key="sheet.name"
                        :title="sheet.title"
                        :icon="sheet.icon"
                        :intro="sheet.intro"
                    >
                        <template v-for="row in sheet.rows" :key="row.key">
                            <FieldRow
                                v-if="row.module !== null"
                                :id="'settings-module-' + row.module.name"
                                :label="'app.modules.names.' + row.module.name"
                            >
                                <template #note>
                                    <p class="default">
                                        <span>{{ t('app.modules.states.' + row.module.state) }}</span>
                                        <span v-if="isPending(row.module)">{{ t('app.modules.pending') }}</span>
                                    </p>
                                    <p v-if="row.module.error !== null" class="default bad">{{ row.module.error }}</p>
                                </template>
                                <CheckBoxInput
                                    v-if="row.module.enabled !== null"
                                    :model-value="row.module.enabled"
                                    :name="'module-' + row.module.name"
                                    :disabled="togglingModule !== null"
                                    :aria-label="t('app.modules.enabled') + ': ' + row.module.name"
                                    @update:model-value="toggleModule(row.module, $event)"
                                    switch
                                />
                            </FieldRow>
                            <FieldRow
                                v-else-if="isVisible(row.settings[0])"
                                :id="fieldAnchor(row.settings[0])"
                                :label="getLabelKey(row)"
                                :hint="getHintKey(row)"
                                :name="row.pair ? null : row.key"
                                :wide="isWide(row.settings[0])"
                            >
                                <template v-if="isRowCustom(row)" #note>
                                    <p class="default">
                                        <span>{{ t('app.settings.default', { value: getDefaultText(row) }) }}</span>
                                        <button type="button" class="btn btn-secondary" @click="resetToDefault(row.settings)">
                                            {{ t('app.settings.reset') }}
                                        </button>
                                    </p>
                                </template>
                                <template v-else-if="isSecretRow(row)" #note>
                                    <p class="default">
                                        <span>{{ getSecretStateText(row.settings[0]) }}</span>
                                        <button
                                            v-if="canClearSecret(row.settings[0])"
                                            type="button"
                                            class="btn btn-secondary"
                                            @click="clearSecret(row.settings[0])"
                                        >
                                            {{ t('app.settings.secret.clear') }}
                                        </button>
                                    </p>
                                </template>
                                <template v-for="(setting, index) in row.settings" :key="setting.key">
                                    <span v-if="index > 0" class="unit">{{ t('app.settings.rangeTo') }}</span>
                                    <NumberInput
                                        v-if="row.pair"
                                        v-model="draft[setting.key]"
                                        :name="setting.key"
                                        :min="setting.minimum"
                                        :max="setting.maximum"
                                        :step="setting.step"
                                        :rules="getRules(setting)"
                                        :aria-label="t('app.settings.fields.' + setting.key)"
                                        :custom-validation-texts="{ fieldLabel: 'app.settings.fields.' + setting.key }"
                                    />
                                    <CheckBoxInput
                                        v-else-if="setting.type === 'boolean'"
                                        v-model="draft[setting.key]"
                                        :name="setting.key"
                                        :aria-label="t('app.settings.fields.' + setting.key)"
                                        :custom-validation-texts="{ fieldLabel: 'app.settings.fields.' + setting.key }"
                                        switch
                                    />
                                    <PasswordInput
                                        v-else-if="setting.secret && setting.type === 'string'"
                                        v-model="draft[setting.key]"
                                        :name="setting.key"
                                        :aria-label="t('app.settings.fields.' + setting.key)"
                                        :custom-validation-texts="{ fieldLabel: 'app.settings.fields.' + setting.key }"
                                    />
                                    <OrderedListInput
                                        v-else-if="setting.type === 'string_list' && hasChoices(setting)"
                                        v-model="draft[setting.key]"
                                        :name="setting.key"
                                        :aria-label="t('app.settings.fields.' + setting.key)"
                                        :custom-validation-texts="{ fieldLabel: 'app.settings.fields.' + setting.key }"
                                        :options="listOptions(setting)"
                                        add-text="app.settings.addMedia"
                                        :fixed="setting.ordering"
                                    />
                                    <SelectInput
                                        v-else-if="setting.type === 'string_list'"
                                        v-model="draft[setting.key]"
                                        :name="setting.key"
                                        :aria-label="t('app.settings.fields.' + setting.key)"
                                        :custom-validation-texts="{ fieldLabel: 'app.settings.fields.' + setting.key }"
                                        :options="listOptions(setting)"
                                        multiple
                                        :taggable="!hasChoices(setting)"
                                        allow-empty
                                    />
                                    <KeysInput
                                        v-else-if="isKeysSetting(setting)"
                                        v-model="draft[setting.key]"
                                        :name="setting.key"
                                        :aria-label="t('app.settings.fields.' + setting.key)"
                                        :custom-validation-texts="{ fieldLabel: 'app.settings.fields.' + setting.key }"
                                        :options="listOptions(setting)"
                                    />
                                    <SelectInput
                                        v-else-if="hasChoices(setting)"
                                        v-model="draft[setting.key]"
                                        :name="setting.key"
                                        :aria-label="t('app.settings.fields.' + setting.key)"
                                        :custom-validation-texts="{ fieldLabel: 'app.settings.fields.' + setting.key }"
                                        :options="listOptions(setting)"
                                    />
                                    <DialInput
                                        v-else-if="setting.type === 'number'"
                                        v-model="draft[setting.key]"
                                        :name="setting.key"
                                        :min="setting.minimum"
                                        :max="setting.maximum"
                                        :aria-label="t('app.settings.fields.' + setting.key)"
                                        :custom-validation-texts="{ fieldLabel: 'app.settings.fields.' + setting.key }"
                                    />
                                    <NumberInput
                                        v-else-if="setting.type === 'integer'"
                                        v-model="draft[setting.key]"
                                        :name="setting.key"
                                        :min="setting.minimum"
                                        :max="setting.maximum"
                                        :step="setting.step"
                                        :rules="getRules(setting)"
                                        :aria-label="t('app.settings.fields.' + setting.key)"
                                        :custom-validation-texts="{ fieldLabel: 'app.settings.fields.' + setting.key }"
                                    />
                                    <TextAreaInput
                                        v-else-if="setting.type === 'text'"
                                        v-model="draft[setting.key]"
                                        :name="setting.key"
                                        :aria-label="t('app.settings.fields.' + setting.key)"
                                        :custom-validation-texts="{ fieldLabel: 'app.settings.fields.' + setting.key }"
                                    />
                                    <GeneralInput
                                        v-else
                                        v-model="draft[setting.key]"
                                        :name="setting.key"
                                        :aria-label="t('app.settings.fields.' + setting.key)"
                                        :custom-validation-texts="{ fieldLabel: 'app.settings.fields.' + setting.key }"
                                        :rules="getRules(setting)"
                                    />
                                    <span
                                        v-if="hasUnit(setting) && index === row.settings.length - 1"
                                        class="unit"
                                    >{{ getUnitText(setting) }}</span>
                                </template>
                            </FieldRow>
                        </template>
                    </AppSheet>
                </div>

                <p v-if="moduleError !== null" class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                    <span>{{ moduleError }}</span>
                </p>
                <p v-if="errorMessage !== null" class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                    <span>{{ errorMessage }}</span>
                </p>
                <SaveBar
                    :text="barText"
                    :is-lit="changedKeys.length > 0"
                    :is-saving="isSubmitting"
                    :save-text="t('app.settings.save')"
                    :cancel-text="t('app.settings.discard')"
                    :is-cancel-off="changedKeys.length === 0"
                    @cancel="discard"
                />
            </Form>
        </div>
    </section>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { Form } from 'vee-validate';
import AppSheet from '../components/AppSheet.vue';
import SaveBar from '../components/SaveBar.vue';
import CheckBoxInput from '../components/form/CheckBoxInput.vue';
import DialInput from '../components/form/DialInput.vue';
import FieldRow from '../components/form/FieldRow.vue';
import GeneralInput from '../components/form/GeneralInput.vue';
import KeysInput from '../components/form/KeysInput.vue';
import NumberInput from '../components/form/NumberInput.vue';
import OrderedListInput from '../components/form/OrderedListInput.vue';
import PasswordInput from '../components/form/PasswordInput.vue';
import SelectInput from '../components/form/SelectInput.vue';
import TextAreaInput from '../components/form/TextAreaInput.vue';
import { INVALID_DATA_STATUS } from '../api/client.js';
import { useRoute, useRouter } from 'vue-router';
import { useAuthStore } from '../stores/auth.js';
import { useModulesStore } from '../stores/modules.js';
import { useSettingsStore } from '../stores/settings.js';
import { getApiErrorText, translateErrors } from '../errorTexts.js';

const NUMERIC_TYPES = ['integer', 'number'];
//The tab the modules and the settings under them are drawn in; the API names it for the settings that go on its sheets
const MODULES_SECTION = 'modules';
//The icon of the sheet of a kind of module that has no settings of its own to take it from
const KIND_ICON = 'lines';
//A closed text with at most this many choices is drawn as keys; with more, as a select
const MAX_KEYS = 5;

const { t, te } = useI18n();
const settings = useSettingsStore();
const modulesStore = useModulesStore();
const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const form = ref(null);
//The values being edited, by key; what differs from the store is what Save sends
const draft = ref({});
//The section the user opened, null until one is: the first
const openedSection = ref(null);
const loadError = ref(null);
const errorMessage = ref(null);
//The module whose switch is being saved, and what went wrong with the last one
const togglingModule = ref(null);
const moduleError = ref(null);
const isSubmitting = ref(false);
const isSaved = ref(false);
//The secrets the user asked to clear: they are sent as an empty text when saved
const clearedKeys = ref([]);

//The settings form is the page itself; the users and logs pages sit under it and keep its side menu
const isForm = computed(function () {
    return route.name === 'settings';
});

const isUsers = computed(function () {
    return !isForm.value && route.name !== 'logs' && route.name !== 'jobs' && route.name !== 'library-maintenance';
});

const isLogs = computed(function () {
    return route.name === 'logs';
});

const isJobs = computed(function () {
    return route.name === 'jobs';
});

//The cleanup of the library page is the one under the settings menu's link
const isLibrary = computed(function () {
    return route.name === 'library-maintenance';
});

//The sections with their sheets, and the rows of each sheet in screen order; the API sends the settings by sheet
const sections = computed(function () {
    const list = [];
    for (const setting of settings.settings ?? []) {
        if (setting.section === null || setting.section === MODULES_SECTION) {
            continue;
        }
        const section = findOrAdd(list, setting.section, function () {
            return { name: setting.section, sheets: [] };
        });
        const sheet = findOrAdd(section.sheets, setting.sheet, function () {
            return {
                name: setting.sheet,
                title: t('app.settings.sheets.' + setting.sheet),
                icon: setting.icon,
                intro: getSheetIntro(setting.sheet),
                settings: []
            };
        });
        sheet.settings.push(setting);
    }
    for (const section of list) {
        for (const sheet of section.sheets) {
            sheet.rows = buildRows(sheet.settings);
        }
    }
    list.push(buildModulesSection());
    return list;
});

//One sheet per kind of module: each module with the settings that are not on a sheet of their own, then the sheet's
function buildModulesSection() {
    const sheets = [];
    for (const module of modulesStore.modules ?? []) {
        const sheet = findOrAdd(sheets, module.kind, function () {
            return newKindSheet(module.kind, KIND_ICON, sheets.length === 0);
        });
        sheet.rows.push({ key: 'module.' + module.name, module: module, settings: [], pair: null });
        const own = [];
        for (const setting of settings.settings ?? []) {
            if (setting.module === module.name && setting.section === null) {
                own.push(setting);
            }
        }
        sheet.rows.push(...buildRows(own));
    }
    for (const setting of settings.settings ?? []) {
        if (setting.section === MODULES_SECTION) {
            const sheet = findOrAdd(sheets, setting.sheet, function () {
                return newKindSheet(setting.sheet, setting.icon, sheets.length === 0);
            });
            sheet.icon = setting.icon;
            sheet.rows.push(...buildRows([setting]));
        }
    }
    return { name: MODULES_SECTION, sheets: sheets };
}

//The restart notice goes once, on the first sheet
function newKindSheet(kind, icon, isFirst) {
    return {
        name: kind,
        title: t('app.modules.kinds.' + kind),
        icon: icon,
        intro: isFirst ? t('app.modules.restart') : null,
        rows: []
    };
}

//The item of the list with this name; a new one made by create goes in when there is none
function findOrAdd(list, name, create) {
    for (const item of list) {
        if (item.name === name) {
            return item;
        }
    }
    const created = create();
    list.push(created);
    return created;
}

//The section on screen; the others stay drawn, hidden, so their fields are checked too
const activeSection = computed(function () {
    return openedSection.value ?? sections.value[0].name;
});

const changedKeys = computed(function () {
    const keys = [];
    for (const setting of settings.settings ?? []) {
        if (isChanged(setting)) {
            keys.push(setting.key);
        }
    }
    return keys;
});

//Saved and nothing changed since, or how many changes wait to be saved
const barText = computed(function () {
    if (isSaved.value && changedKeys.value.length === 0) {
        return t('app.settings.saved');
    }
    return t('app.settings.changes', changedKeys.value.length);
});

load();

//The draft is filled before the form is drawn, and takes the settings it does not have yet
watch(function () {
    return settings.settings;
}, followStore, { deep: true, immediate: true });

//A changed draft is not saved yet; sync, so the saved text goes away even when Save itself changes the draft
watch(draft, function () {
    isSaved.value = false;
}, { deep: true, flush: 'sync' });

async function load() {
    loadError.value = null;
    try {
        await Promise.all([settings.loadSettings(), modulesStore.loadModules()]);
    } catch (error) {
        loadError.value = error;
        throw error;
    }
    for (const setting of settings.settings) {
        if (getSectionName(setting) === null) {
            throw new Error('Setting without a sheet or a module: ' + setting.key);
        }
    }
    discard();
}

function followStore(newSettings) {
    if (newSettings === null) {
        return;
    }
    for (const setting of newSettings) {
        if (draft.value[setting.key] === undefined) {
            draft.value[setting.key] = getDraftValue(setting);
        }
    }
}

function discard() {
    const values = {};
    for (const setting of settings.settings ?? []) {
        values[setting.key] = getDraftValue(setting);
    }
    draft.value = values;
    clearedKeys.value = [];
    errorMessage.value = null;
    form.value?.setErrors({});
}

//The name of the section a setting is drawn in: its sheet's, or the modules one when it hangs from a module
function getSectionName(setting) {
    if (setting.section !== null) {
        return setting.section;
    }
    return setting.module === null ? null : MODULES_SECTION;
}

function findSetting(key) {
    for (const setting of settings.settings) {
        if (setting.key === key) {
            return setting;
        }
    }
    return null;
}

//A setting is a row of its own; the first of a pair takes the second one into its row
function buildRow(setting) {
    if (setting.pair_key === null) {
        return { key: setting.key, module: null, settings: [setting], pair: null };
    }
    return {
        key: setting.key,
        module: null,
        settings: [setting, findSetting(setting.pair_key)],
        pair: setting.pair_name
    };
}

//The rows of some settings, in their order; the second of a pair is not a row
function buildRows(list) {
    const seconds = new Set();
    for (const setting of list) {
        if (setting.pair_key !== null) {
            seconds.add(setting.pair_key);
        }
    }
    const rows = [];
    for (const setting of list) {
        if (!seconds.has(setting.key)) {
            rows.push(buildRow(setting));
        }
    }
    return rows;
}

function fieldAnchor(setting) {
    return 'settings-field-' + setting.key;
}

//The label of a row: the pair's own, or the one of its setting
function getLabelKey(row) {
    if (row.pair) {
        return 'app.settings.pairs.' + row.pair + '.label';
    }
    return 'app.settings.fields.' + row.key;
}

//The hint of a row, null when its locale has no text for it
function getHintKey(row) {
    const key = row.pair ? 'app.settings.pairs.' + row.pair + '.hint' : 'app.settings.hints.' + row.key;
    return te(key) ? key : null;
}

//The text under the title of a sheet, null when its locale has none
function getSheetIntro(name) {
    const key = 'app.settings.sheetHints.' + name;
    return te(key) ? t(key) : null;
}

//From the users or logs pages the settings page comes back first, then its section opens
async function openSection(name) {
    if (!isForm.value) {
        await router.push({ name: 'settings' });
    }
    openedSection.value = name;
}

function isActiveSection(name) {
    return isForm.value && activeSection.value === name;
}

//How many changed settings a section holds, so the menu shows them
function countChanged(section) {
    let count = 0;
    for (const sheet of section.sheets) {
        for (const row of sheet.rows) {
            for (const setting of row.settings) {
                if (changedKeys.value.includes(setting.key)) {
                    count += 1;
                }
            }
        }
    }
    return count;
}

function isVisible(setting) {
    return setting.visible_when_key === null || draft.value[setting.visible_when_key] === setting.visible_when_value;
}

//The switch is saved but the module changes on the next start
function isPending(module) {
    return module.enabled !== null && (module.state === 'running') !== module.enabled;
}

async function toggleModule(module, enabled) {
    togglingModule.value = module.name;
    moduleError.value = null;
    try {
        await modulesStore.saveEnabled(module.name, enabled);
    } catch (error) {
        moduleError.value = getApiErrorText(error);
    } finally {
        togglingModule.value = null;
    }
}

//What the form starts with: a secret never comes from the API, its input starts empty
function getDraftValue(setting) {
    return setting.secret ? '' : copyValue(setting.value);
}

//A secret changes when something is typed or when it is to be cleared; the rest, when it differs from the saved value
function isChanged(setting) {
    if (setting.secret) {
        return draft.value[setting.key] !== '' || clearedKeys.value.includes(setting.key);
    }
    return !isSame(draft.value[setting.key], setting.value, setting);
}

function isSecretRow(row) {
    return row.settings[0].secret;
}

//Stored or not as the API says, or about to be cleared
function getSecretStateText(setting) {
    if (clearedKeys.value.includes(setting.key)) {
        return t('app.settings.secret.willClear');
    }
    return setting.has_value ? t('app.settings.secret.stored') : t('app.settings.secret.notSet');
}

function canClearSecret(setting) {
    return setting.has_value && !clearedKeys.value.includes(setting.key);
}

//The input is emptied too: what was typed does not replace the secret that goes away
function clearSecret(setting) {
    draft.value[setting.key] = '';
    clearedKeys.value.push(setting.key);
}

function isNumeric(setting) {
    return NUMERIC_TYPES.includes(setting.type);
}

function getRules(setting) {
    if (!isNumeric(setting)) {
        return '';
    }
    const rules = ['required'];
    if (setting.type === 'integer') {
        rules.push('integer');
    }
    if (setting.minimum !== null) {
        rules.push('min_value:' + setting.minimum);
    }
    if (setting.maximum !== null) {
        rules.push('max_value:' + setting.maximum);
    }
    return rules.join('|');
}

function hasUnit(setting) {
    return setting.unit !== null;
}

function getUnitText(setting) {
    return t('app.settings.units.' + setting.unit);
}

//A closed text with few choices is drawn as keys
function isKeysSetting(setting) {
    return setting.type === 'string' && hasChoices(setting) && setting.choices.length <= MAX_KEYS;
}

//Lists, selects and texts take the room of the row; switches, keys and numbers keep their width
function isWide(setting) {
    if (setting.type === 'boolean' || isNumeric(setting) || isKeysSetting(setting)) {
        return false;
    }
    return true;
}

//Whether a setting of the row is away from its default: the row then says so
function isRowCustom(row) {
    for (const setting of row.settings) {
        if (!setting.secret && !isSame(draft.value[setting.key], setting.default, setting)) {
            return true;
        }
    }
    return false;
}

//The default of the row as its note reads it: a pair reads 15 a 1200
function getDefaultText(row) {
    const values = [];
    for (const setting of row.settings) {
        values.push(formatValue(setting.default, setting));
    }
    return values.join(' ' + t('app.settings.rangeTo') + ' ');
}

//Each setting of the row goes back to its default
function resetToDefault(rowSettings) {
    for (const setting of rowSettings) {
        draft.value[setting.key] = copyValue(setting.default);
    }
}

//A closed list offers its choices; any other list takes what is typed, and the values typed so far are the options
function listOptions(setting) {
    const options = [];
    if (hasChoices(setting)) {
        for (const value of setting.choices) {
            options.push({ value: value, label: choiceLabel(setting, value) });
        }
        return options;
    }
    for (const value of draft.value[setting.key] ?? []) {
        options.push({ value: value, label: value });
    }
    return options;
}

//A list with a closed set of values: its options are the choices
function hasChoices(setting) {
    return Array.isArray(setting.choices);
}

//The translated label of a choice; the raw value when the locale has none. The choices of an order are modules
function choiceLabel(setting, value) {
    if (setting.ordering) {
        const moduleKey = 'app.modules.names.' + value;
        return te(moduleKey) ? t(moduleKey) : value;
    }
    const key = 'app.settings.choices.' + setting.key + '.' + choiceSlug(value);
    return te(key) ? t(key) : value;
}

//Lowercase, every run of other characters turned into _ and trimmed: 12" Vinyl is 12_vinyl
function choiceSlug(value) {
    return value.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
}

//A number input gives text: '3' and 3 are the same value
function toValue(value, setting) {
    if (isNumeric(setting) && value !== '' && value !== null) {
        return Number(value);
    }
    return value;
}

function isSame(value, other, setting) {
    return JSON.stringify(toValue(value, setting)) === JSON.stringify(other);
}

function copyValue(value) {
    return Array.isArray(value) ? value.slice() : value;
}

function formatValue(value, setting) {
    if (typeof value === 'boolean') {
        return value ? t('app.settings.yes') : t('app.settings.no');
    }
    if (Array.isArray(value)) {
        return value.map(function (item) {
            return choiceLabel(setting, item);
        }).join(', ');
    }
    //A closed text shows its label, not the raw value
    if (typeof value === 'string' && hasChoices(setting)) {
        return choiceLabel(setting, value);
    }
    if (value === '') {
        return t('app.settings.empty');
    }
    //A pasted file is not repeated in the note
    if (setting.type === 'text') {
        return '…';
    }
    return String(value);
}

//Only the changed keys; the API checks them all again and answers by key
async function submit() {
    isSubmitting.value = true;
    isSaved.value = false;
    errorMessage.value = null;
    const values = {};
    const bySetting = {};
    for (const setting of settings.settings) {
        bySetting[setting.key] = setting;
    }
    for (const key of changedKeys.value) {
        values[key] = toValue(draft.value[key], bySetting[key]);
    }
    try {
        await settings.saveSettings(values);
        discard();
        isSaved.value = true;
    } catch (error) {
        if (error.statusCode !== INVALID_DATA_STATUS) {
            errorMessage.value = getApiErrorText(error);
            return;
        }
        await showErrors(error.errors);
    } finally {
        isSubmitting.value = false;
    }
}

//The client rules found an error: the first field with one is shown
async function onInvalidSubmit(context) {
    await showFirstError(context.errors);
}

//Goes to the section of the first field with an error, then scrolls its row into view
async function showFirstError(errors) {
    for (const setting of settings.settings) {
        if (errors[setting.key]) {
            openedSection.value = getSectionName(setting);
            await nextTick();
            document.getElementById(fieldAnchor(setting))?.scrollIntoView({ behavior: 'smooth', block: 'center' });
            return;
        }
    }
}

//Codes into the texts of the locale, then the first field with an error is shown
async function showErrors(errors) {
    const texts = translateErrors(errors, 'app.validation');
    form.value.setErrors(texts);
    await showFirstError(texts);
}
</script>
