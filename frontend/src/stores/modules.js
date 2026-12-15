import { defineStore } from 'pinia';
import { ref } from 'vue';
import { getModules, updateModule } from '../api/modules.js';

//The modules of the settings page, as the server found them; their switch applies on a restart
export const useModulesStore = defineStore('modules', function () {
    //null until loaded
    const modules = ref(null);

    async function loadModules() {
        modules.value = await getModules();
    }

    //The answer is the module with its saved switch; its state stays what it is until the restart
    async function saveEnabled(name, enabled) {
        const saved = await updateModule(name, enabled);
        for (let index = 0; index < modules.value.length; index++) {
            if (modules.value[index].name === name) {
                modules.value[index] = saved;
            }
        }
    }

    function reset() {
        modules.value = null;
    }

    return {
        modules,
        loadModules,
        saveEnabled,
        reset
    };
});
