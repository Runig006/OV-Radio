import { defineStore } from 'pinia';
import { ref } from 'vue';
import { getModules, saveModuleSwitch } from '../api/modules.js';
import { listSettings, saveSettingRows } from '../api/settings.js';

//The modules of the settings page as QUERY /modules/list gives them, and the rows of the settings table. The settings
//of a module are the rows whose key starts with its name; the system ones are the rest
export const useModulesStore = defineStore('modules', function () {
    //null until loaded
    const modules = ref(null);
    //The rows of the table by key: {id, key, type, options, value, is_set}
    const rows = ref({});

    async function loadModules() {
        const loaded = await Promise.all([getModules(), loadRows()]);
        modules.value = loaded[0];
    }

    async function loadRows() {
        const byKey = {};
        const list = await listSettings();
        for (const row of list) {
            byKey[row.key] = row;
        }
        rows.value = byKey;
    }

    //A row as the settings form wants it: a select is a text with choices, a multiselect a list of them, a secret a
    //hidden text that says whether it has a value, min and max its limits. No default: the backend creates every row
    //with its default as the value
    function buildDefinition(row) {
        const options = row.options ?? {};
        let type = row.type;
        if (type === 'select' || type === 'secret') {
            type = 'string';
        }
        return {
            key: row.key,
            type: type,
            default: null,
            secret: row.type === 'secret',
            isSet: row.is_set === true,
            multiline: options.multiline === true,
            savedAt: row.updated_at ?? null,
            minimum: options.min ?? null,
            maximum: options.max ?? null,
            choices: options.choices ?? null
        };
    }

    function isModuleKey(key) {
        for (const module of modules.value ?? []) {
            if (key.startsWith(module.name + '.')) {
                return true;
            }
        }
        return false;
    }

    //A hidden row is kept by the backend for the code only (a pause, say): the page does not show it
    function isHidden(row) {
        const options = row.options ?? {};
        return options.is_hidden === true;
    }

    function listModuleDefinitions(name) {
        const definitions = [];
        for (const row of Object.values(rows.value)) {
            if (row.key.startsWith(name + '.') && !isHidden(row)) {
                definitions.push(buildDefinition(row));
            }
        }
        return definitions;
    }

    function listCoreDefinitions() {
        const definitions = [];
        for (const row of Object.values(rows.value)) {
            if (!isModuleKey(row.key) && !isHidden(row)) {
                definitions.push(buildDefinition(row));
            }
        }
        return definitions;
    }

    //The values of a list of definitions the way the form shows them: a secret has none (the form leaves it empty)
    function valuesOf(definitions) {
        const values = {};
        for (const definition of definitions) {
            const row = rows.value[definition.key];
            if (definition.secret) {
                values[definition.key] = null;
            } else if (row !== undefined && row.value !== null && row.value !== undefined) {
                values[definition.key] = row.value;
            }
        }
        return values;
    }

    //values: {key: value}, only the ones that change; answers after the table is read again
    async function saveValues(values) {
        const items = [];
        for (const [key, value] of Object.entries(values)) {
            const row = rows.value[key];
            if (row === undefined) {
                items.push({ key: key, value: value });
            } else {
                items.push({ id: row.id, value: value });
            }
        }
        if (items.length === 0) {
            return;
        }
        await saveSettingRows(items);
        await loadRows();
    }

    //The switch of a module, which starts or stops it at once; the module comes back as the list has it
    async function switchModule(name, isEnabled) {
        const switched = await saveModuleSwitch(name, isEnabled);
        const list = [];
        for (const module of modules.value) {
            list.push(module.name === name ? switched : module);
        }
        modules.value = list;
    }

    function reset() {
        modules.value = null;
        rows.value = {};
    }

    return {
        modules,
        rows,
        loadModules,
        listModuleDefinitions,
        listCoreDefinitions,
        valuesOf,
        saveValues,
        switchModule,
        reset
    };
});
