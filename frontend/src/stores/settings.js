import { defineStore } from 'pinia';
import { ref } from 'vue';
import { getSettings, updateSettings } from '../api/settings.js';
import { applyLanguage } from '../i18n.js';

//The one setting that changes the texts of the whole front
const LANGUAGE_KEY = 'system.language';

//The settings of the admin area, in the order of the API; settings.updated of the events socket keeps them current
export const useSettingsStore = defineStore('settings', function () {
    //null until loaded
    const settings = ref(null);

    async function loadSettings() {
        settings.value = await getSettings();
    }

    async function saveSettings(values) {
        settings.value = await updateSettings(values);
        //The language switches now, not only when the socket brings the change back
        if (Object.hasOwn(values, LANGUAGE_KEY)) {
            applyLanguage(values[LANGUAGE_KEY]);
        }
    }

    //{key: value} of the keys that changed, from any session; a secret comes as {has_value}
    function applyUpdate(values) {
        //Before the null check: the language switches even when this page never loaded the settings
        if (Object.hasOwn(values, LANGUAGE_KEY)) {
            applyLanguage(values[LANGUAGE_KEY]);
        }
        if (settings.value === null) {
            return;
        }
        for (const setting of settings.value) {
            if (!Object.hasOwn(values, setting.key)) {
                continue;
            }
            if (setting.secret) {
                setting.has_value = values[setting.key].has_value;
            } else {
                setting.value = values[setting.key];
            }
        }
    }

    function reset() {
        settings.value = null;
    }

    return {
        settings,
        loadSettings,
        saveSettings,
        applyUpdate,
        reset
    };
});
