import { computed, ref } from 'vue';
import { getDownloadForms } from './api/downloads.js';
import { i18n, moduleLabel, textOr } from './i18n.js';
import { useToastStore } from './stores/toasts.js';

//The label of a type from app.sourceTypes; the type itself when none is written
export function getSourceTypeLabel(type) {
    return textOr("app.sourceTypes['" + type + "'].label", type);
}

//The options of the select of the forms, each by its place in the list: a type with several forms says the modules of
//each one
export function buildFormOptions(forms) {
    const totalByType = {};
    for (const form of forms) {
        totalByType[form.type] = (totalByType[form.type] ?? 0) + 1;
    }
    const options = [];
    for (const [index, form] of forms.entries()) {
        let label = getSourceTypeLabel(form.type);
        if (totalByType[form.type] > 1) {
            const modules = form.modules.map(moduleLabel).join(', ');
            label = i18n.global.t('app.sourceTypeOfModules', {
                type: label,
                modules: modules
            });
        }
        options.push({
            value: index,
            label: label
        });
    }
    return options;
}

//The place of the form that draws a saved source, one of its type with every field of its ref: the one of the module it
//was written with, else the first; -1 when there is none
export function findFormIndex(forms, source) {
    let firstIndex = -1;
    for (const [index, form] of forms.entries()) {
        if (form.type !== source.type || !hasFields(form, Object.keys(source.ref))) {
            continue;
        }
        if (form.modules.includes(source.module)) {
            return index;
        }
        if (firstIndex === -1) {
            firstIndex = index;
        }
    }
    return firstIndex;
}

function hasFields(form, keys) {
    const fieldKeys = form.fields.map(function (field) {
        return field.key;
    });
    return keys.every(function (key) {
        return fieldKeys.includes(key);
    });
}

//The form of a source to add, the same one in the Add page and in a radio: the form chosen, by its place in the list,
//and the ref it asks for, drawn by SourceFields.vue. loadForms asks for the forms; the page that sends the source reads
//the type of selectedForm and reference
export function useSourceForm() {
    const toasts = useToastStore();
    const forms = ref(null);
    const formIndex = ref(null);
    const reference = ref({});

    const selectedForm = computed(function () {
        if (formIndex.value === null) {
            return null;
        }
        return forms.value[formIndex.value];
    });

    //Every required field has a value
    const isComplete = computed(function () {
        for (const field of selectedForm.value.fields) {
            const value = reference.value[field.key];
            if (field.required === true && (value === null || value === undefined || value === '')) {
                return false;
            }
        }
        return true;
    });

    const formOptions = computed(function () {
        return buildFormOptions(forms.value ?? []);
    });

    //The forms of the loaded download modules; the first one is chosen
    async function loadForms() {
        try {
            forms.value = await getDownloadForms();
            if (forms.value.length > 0) {
                formIndex.value = 0;
            }
        } catch (error) {
            toasts.showError(error);
        }
    }

    return {
        forms,
        formIndex,
        reference,
        selectedForm,
        isComplete,
        formOptions,
        loadForms
    };
}
