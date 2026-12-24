import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { getDownloadTypes } from './api/downloads.js';
import { useToastStore } from './stores/toasts.js';

//The form of a source to add, the same one in the Add page and in a radio: the type chosen and the ref its module asks for,
//drawn by SourceFields.vue. loadTypes asks for the types; the page that sends the form reads type and reference
export function useSourceForm() {
    const { t, te } = useI18n();
    const toasts = useToastStore();
    const types = ref(null);
    const type = ref(null);
    const reference = ref({});

    //The type chosen, with its module and the fields of its ref
    const selectedType = computed(function () {
        for (const item of types.value ?? []) {
            if (item.type === type.value) {
                return item;
            }
        }
        return null;
    });

    //Every required field has a value
    const isComplete = computed(function () {
        for (const field of selectedType.value.fields) {
            const value = reference.value[field.key];
            if (field.required === true && (value === null || value === undefined || value === '')) {
                return false;
            }
        }
        return true;
    });

    const typeOptions = computed(function () {
        const options = [];
        for (const item of types.value ?? []) {
            options.push({ value: item.type, label: getTypeLabel(item.type) });
        }
        return options;
    });

    //The label of a type from app.sourceTypes; the type itself when none is written
    function getTypeLabel(typeName) {
        const key = "app.sourceTypes['" + typeName + "'].label";
        return te(key) ? t(key) : typeName;
    }

    //The types the loaded download modules handle; the first one is chosen
    async function loadTypes() {
        try {
            types.value = await getDownloadTypes();
            if (types.value.length > 0) {
                type.value = types.value[0].type;
            }
        } catch (error) {
            toasts.showError(error);
        }
    }

    return {
        types,
        type,
        reference,
        selectedType,
        isComplete,
        typeOptions,
        loadTypes
    };
}
