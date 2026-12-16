<template>
    <div class="dms-table-size-selector">
        <SelectInput name="pageSelector" :modelValue="api.getPageSize()" :options="api.getPageOptions()" :open-direction="openDirection" @update:modelValue="onInput"/>
    </div>
</template>

<script setup>
import { computed } from 'vue'
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue'

const props = defineProps({
    api: {
        type: Object,
        required: true,
    },
    // 'above' when the selector sits at the foot of the page
    openDirection: {
        type: String,
        default: ''
    },
})
function onInput(val) {
    const num = Number(val)
    if (!Number.isNaN(num)) {
        props.api.setPageSize(num);
    }
}
</script>
