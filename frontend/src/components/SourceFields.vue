<template>
    <div class="source-fields">
        <SelectInput v-model="type" name="type" label="radio.add.type" :options="typeOptions" />
        <ModuleSettingsForm
            v-if="selectedType !== null"
            v-model="reference"
            :definitions="selectedType.fields"
            :module-name="selectedType.module"
            group="refs"
        />
    </div>
</template>

<script setup>
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import ModuleSettingsForm from './ModuleSettingsForm.vue';

//The type of a source and the fields of its ref, drawn from what useSourceForm (sourceForm.js) holds: the page keeps the
//type and the reference in it, and sends them
defineProps({
    typeOptions: { type: Array, required: true },
    //The type chosen as the API sends it, with its module and fields; null while there is none
    selectedType: { type: Object, default: null }
});
const type = defineModel('type');
const reference = defineModel('reference');
</script>
