<template>
    <div v-if="selectable && api.getSelectedCount() > 0" class="dms-table-selection-bar">
        <span>{{ $t('table.selectedRows', { n: api.getSelectedCount() }, api.getSelectedCount()) }}</span>
        <button class="dms-table-selection-bar-clear" @click="api.clearSelection()">
            <i class="fa-solid fa-xmark"></i>
        </button>
    </div>
</template>
<script setup>
const props = defineProps({
    api: {
        type: Object,
        required: true
    },
    table: {
        type: Object,
        required: true
    },
    selectable: {
        type: Boolean,
        default: false
    }
})
</script>
