<template>
    <FormPrinter
        class="module-settings-form"
        :schema="schema"
        :item="item"
        :registered-components="REGISTERED_COMPONENTS"
    />
</template>

<script setup>
import { computed, reactive, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import FormPrinter from '@doubledot/dmsc/components/form/formPrinter.vue';
import { sameJSON } from '@doubledot/dmsc/js/utils.js';
import SecretInput from './form/SecretInput.vue';
import FilesInput from './form/FilesInput.vue';
import CheckboxesInput from './form/CheckboxesInput.vue';

//The settings of a module (or the system ones) drawn by formPrinter: definitions: [{ key, type:
//'string'|'int'|'float'|'bool'|'list'|'multiselect'|'files', default, secret, isSet, multiline, savedAt, minimum,
//maximum, choices }] modelValue: { [key]: value }, the full key as the definition has it moduleName: the section,
//'core' when it is not given; its texts are read from the locales of the front at
//moduleSettings.core.<group>.<key>.label, .help and .choices.<choice> for the system ones, and at
//<moduleName>.<group>.<key>.label, .help and .choices.<choice> for a module (texts the API gives), <key> being the key
//without the <moduleName>. prefix group: 'settings', or 'refs' for the fields of the ref of a source namePrefix: goes
//before the names of the fields, so two forms inside one vee-validate form do not share them
const props = defineProps({
    definitions: { type: Array, required: true },
    modelValue: {
        type: Object,
        default: function () {
            return {};
        }
    },
    moduleName: { type: String, default: '' },
    group: { type: String, default: 'settings' },
    namePrefix: { type: String, default: '' },
});
const emit = defineEmits(['update:modelValue']);

const { t, te } = useI18n();

//The decimals a float is edited with
const FLOAT_DECIMALS = 2;

//The fields formPrinter does not draw itself
const REGISTERED_COMPONENTS = {
    secret: SecretInput,
    files: FilesInput,
    checkboxes: CheckboxesInput,
};

const namespace = computed(function () {
    if (props.moduleName !== '') {
        return props.moduleName;
    }
    return 'core';
});

//The key of a setting inside its module: youtube.timeout_seconds is timeout_seconds; a system key stays whole
function localKey(definition) {
    if (namespace.value !== 'core' && definition.key.startsWith(namespace.value + '.')) {
        return definition.key.slice(namespace.value.length + 1);
    }
    return definition.key;
}

//The form works on names without dots (formPrinter reads a dot as a path); the model keeps the full keys
function fieldName(definition) {
    return props.namePrefix + 'f_' + definition.key.replace(/[^a-zA-Z0-9_]/g, '_');
}

//The key of a text: the system ones live under moduleSettings.core, a module's under its own name
function textKey(definition, suffix) {
    if (namespace.value === 'core') {
        return 'moduleSettings.core.' + props.group + '.' + localKey(definition) + '.' + suffix;
    }
    return namespace.value + '.' + props.group + '.' + localKey(definition) + '.' + suffix;
}

//The model of the form: a value per field, the default where the model has none
const item = reactive({});

function readModel() {
    const values = {};
    for (const definition of props.definitions) {
        const value = props.modelValue?.[definition.key];
        if (value !== undefined) {
            values[fieldName(definition)] = value;
        } else if (definition.secret) {
            values[fieldName(definition)] = null;
        } else {
            values[fieldName(definition)] = definition.default ?? emptyValue(definition);
        }
    }
    return values;
}

//What a setting holds when it has no value nor default
function emptyValue(definition) {
    if (definition.type === 'bool') {
        return false;
    }
    if (definition.type === 'list' || definition.type === 'multiselect') {
        return [];
    }
    return null;
}

function writeModel() {
    const values = {};
    for (const definition of props.definitions) {
        values[definition.key] = toValue(item[fieldName(definition)], definition);
    }
    return values;
}

//A number input gives text: '3' and 3 are the same value; no value is null
function toValue(value, definition) {
    if (definition.type === 'int' || definition.type === 'float') {
        if (value === '' || value === null || value === undefined || Number.isNaN(Number(value))) {
            return null;
        }
        return Number(value);
    }
    if (definition.type === 'string' && value === '') {
        return null;
    }
    return value ?? null;
}

watch(
    function () {
        return [props.definitions, props.modelValue];
    },
    function () {
        const incoming = readModel();
        for (const name of Object.keys(item)) {
            if (!(name in incoming)) {
                delete item[name];
            }
        }
        for (const [name, value] of Object.entries(incoming)) {
            if (!sameJSON({ v: item[name] ?? null }, { v: value ?? null })) {
                item[name] = value;
            }
        }
    },
    { immediate: true, deep: true }
);

watch(
    item,
    function () {
        const values = writeModel();
        if (!sameJSON(values, props.modelValue ?? {})) {
            emit('update:modelValue', values);
        }
    },
    { deep: true }
);

//The rules of vee-validate of a setting: a required one, or one with a default, cannot be left empty
function rulesOf(definition) {
    const rules = [];
    const hasDefault = definition.default !== null && definition.default !== undefined;
    //A switch, a list and a secret can be empty
    const canBeEmpty = ['bool', 'list', 'multiselect'].includes(definition.type) || definition.secret === true;
    if ((definition.required === true || hasDefault) && !canBeEmpty) {
        rules.push('required');
    }
    if (definition.type === 'int') {
        rules.push('integer');
    }
    if (definition.type === 'int' || definition.type === 'float') {
        if (definition.minimum !== null && definition.minimum !== undefined) {
            rules.push('min_value:' + definition.minimum);
        }
        if (definition.maximum !== null && definition.maximum !== undefined) {
            rules.push('max_value:' + definition.maximum);
        }
    }
    return rules.join('|');
}

function hasChoices(definition) {
    return Array.isArray(definition.choices);
}

//The translated label of a choice (settings.<key>.choices.<choice>); the raw choice when the module has none
function choiceOptions(definition) {
    return definition.choices.map(function (choice) {
        const key = textKey(definition, 'choices.' + choice);
        return { value: choice, label: te(key) ? t(key) : String(choice) };
    });
}

//A list with no choices is free: its options are what it holds
function listOptions(definition) {
    const options = [];
    for (const value of item[fieldName(definition)] ?? []) {
        options.push({ value: value, label: String(value) });
    }
    return options;
}

function buildField(definition) {
    const labelKey = textKey(definition, 'label');
    const helpKey = textKey(definition, 'help');
    const field = {
        name: fieldName(definition),
        label: te(labelKey) ? labelKey : localKey(definition),
        hint: te(helpKey) ? helpKey : null,
        rules: rulesOf(definition),
        customValidationTexts: { fieldLabel: te(labelKey) ? labelKey : localKey(definition) },
    };
    if (definition.type === 'bool') {
        return { ...field, type: 'checkbox', switch: true };
    }
    if (definition.type === 'int' || definition.type === 'float') {
        const number = { ...field, type: 'number' };
        if (definition.minimum !== null && definition.minimum !== undefined) {
            number.min = definition.minimum;
        }
        if (definition.maximum !== null && definition.maximum !== undefined) {
            number.max = definition.maximum;
        }
        if (definition.type === 'float') {
            number.decimals = FLOAT_DECIMALS;
        } else {
            number.stepper = true;
        }
        return number;
    }
    if (definition.type === 'list') {
        if (hasChoices(definition)) {
            return {
                ...field,
                type: 'select',
                multiple: true,
                allowEmpty: true,
                options: choiceOptions(definition)
            };
        }
        return {
            ...field,
            type: 'select',
            multiple: true,
            taggable: true,
            allowEmpty: true,
            options: listOptions(definition)
        };
    }
    //Every choice is a checkbox, the value the list of the checked ones
    if (definition.type === 'multiselect') {
        return {
            name: field.name,
            type: 'checkboxes',
            attrs: {
                label: field.label,
                hint: field.hint,
                options: choiceOptions(definition),
            },
        };
    }
    if (hasChoices(definition)) {
        return { ...field, type: 'select', options: choiceOptions(definition) };
    }
    if (definition.secret) {
        return {
            name: field.name,
            type: 'secret',
            attrs: {
                label: field.label,
                hint: field.hint,
                isSet: definition.isSet,
                multiline: definition.multiline,
                savedAt: definition.savedAt,
            },
        };
    }
    if (definition.type === 'files') {
        return {
            name: field.name,
            type: 'files',
            attrs: {
                label: field.label,
                hint: field.hint,
            },
        };
    }
    return { ...field, type: 'text' };
}

const schema = computed(function () {
    const fields = [];
    for (const definition of props.definitions) {
        fields.push(buildField(definition));
    }
    return fields;
});
</script>
