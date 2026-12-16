import { defineStore } from 'pinia';
import { ref } from 'vue';
import { getCoreSettings, getModules } from '../api/modules.js';
import { saveSettingRows, scrollSettings } from '../api/settings.js';

//The modules of the settings page as QUERY /modules/list gives them, the core settings, and the values saved in the settings table
export const useModulesStore = defineStore('modules', function () {
    //null until loaded
    const modules = ref(null);
    //{settings: [definition], translations}; null until loaded
    const core = ref(null);
    //The rows of the table by key: {id, key, value, is_set}
    const rows = ref({});

    async function loadModules() {
        const loaded = await Promise.all([getModules(), getCoreSettings(), loadRows()]);
        modules.value = loaded[0];
        core.value = loaded[1];
    }

    async function loadRows() {
        const byKey = {};
        let afterId = null;
        do {
            const page = await scrollSettings(afterId);
            for (const row of page.items) {
                byKey[row.key] = row;
            }
            afterId = page.next_after_id;
        } while (afterId !== null);
        rows.value = byKey;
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

    function isSecretSet(key) {
        return rows.value[key] !== undefined && rows.value[key].is_set === true;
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

    function reset() {
        modules.value = null;
        core.value = null;
        rows.value = {};
    }

    return {
        modules,
        core,
        rows,
        loadModules,
        valuesOf,
        isSecretSet,
        saveValues,
        reset
    };
});
