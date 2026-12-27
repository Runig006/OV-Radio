<template>
    <div class="source-fields">
        <SelectInput v-model="formIndex" name="type" label="radio.add.type" :options="formOptions" />
        <ModuleSettingsForm
            v-if="selectedForm !== null"
            v-model="reference"
            :definitions="selectedForm.fields"
            :module-name="selectedForm.modules[0]"
            group="refs"
        />
    </div>
</template>

<script setup>
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import ModuleSettingsForm from './ModuleSettingsForm.vue';

//The form of a source and the fields of its ref, drawn from what useSourceForm (sourceForm.js) holds: the page keeps
//the form chosen and the reference in it, and sends them
defineProps({
    formOptions: { type: Array, required: true },
    //The form chosen as the API sends it, with its type, modules and fields; null while there is none
    selectedForm: { type: Object, default: null }
});
const formIndex = defineModel('formIndex');
const reference = defineModel('reference');
</script>
