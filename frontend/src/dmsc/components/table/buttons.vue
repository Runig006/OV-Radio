<template>
    <div class="dms-table-buttons">
        <div
            v-for="button in actions"
            class="fs-5 btn-link dms-table-btn"
            :class="{ disabled: isDisabled(button), active: button.active }"
            @click="!isDisabled(button) && onButtonClick(button)"
            :title="button.text">
            <i v-if="button.icon" :class="button.icon"></i>
            <span v-if="button.badge" class="dms-table-btn-badge"></span>
        </div>
    </div>
    <div v-if="open" class="dms-table-columns-panel">
        <div class="dms-table-columns-panel-body">
            <div v-for="col in hideableColumns" :key="col.id">
                <CheckBoxInput
                    :model-value="isVisible(col.id)"
                    :name="`col-${col.id}`"
                    :label="(typeof col.columnDef.header === 'function' ? col.columnDef.header() : col.columnDef.header) ?? col.id"
                    @update:model-value="val => onToggle(col.id, val)"
                />
            </div>

        </div>
    </div>
</template>
<script setup>
import { computed, ref, watch, onMounted, onBeforeUnmount, nextTick, reactive } from 'vue'
import CheckBoxInput from '~doubledot/dmsc/components/form/inputs/checkBoxInput.vue';

const props = defineProps({
    api: {
        type: Object,
        required: true
    },
    actions: {
        type: Object,
        required: true,
    },
    table: {
        type: Object,
        required: true
    }
})

const root = ref(null)
const open = ref(false)

function isVisible(id) {
    const vis = props.api.getColumnVisibility?.() ?? {}
    return vis[id] !== false
}
const hideableColumns = computed(() =>
    props.table.getAllLeafColumns().filter((c) => c.columnDef && c.columnDef.enableHiding !== false)
)

function onToggle(columnId, value) {
    props.api.setColumnVisible?.(columnId, value)
}

function togglePanel() {
    open.value = !open.value
}

function isDisabled(button) {
    if (!button.disabled) {
        return false
    }
    return typeof button.disabled === 'function' ? button.disabled() : button.disabled
}

function onButtonClick(button) {
    switch (button.action) {
        case 'columnVisible':
            togglePanel()
            break
        default:
            button.action(props.table, props.api)
            break
    }
}
</script>