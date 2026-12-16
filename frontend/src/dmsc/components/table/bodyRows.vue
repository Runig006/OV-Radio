<!-- TableBodyRows
    Renders body rows. Each row gets a main <tr>; when columns are collapsed
    (responsive) an expandable sub-row shows those cells vertically.

    Selection (selectable prop):
    · Mouse  — click: exclusive | Ctrl+click: toggle | Shift: range | Shift+Ctrl: add range
    · Touch  — long press (500ms) enters multi-select; taps toggle rows
-->
<template>
    <template v-for="row in table.getRowModel().rows" :key="row.id">
        <tr :data-row-id="row.id"
            :class="{ 'is-selected': selectable && row.getIsSelected(), 'row-dragover': rowDraggable && dragOverId === row.id }"
            :draggable="rowDraggable ? 'true' : undefined"
            @click="handleRowClick($event, row)"
            @pointerdown="handlePointerDown($event, row)"
            @pointerup="cancelLongPress()"
            @pointermove="cancelLongPress($event)"
            
            @dragstart="rowDraggable && onDragStart(row)"
            @dragover.prevent="rowDraggable && onDragOver(row)"
            @dragleave="rowDraggable && (dragOverId = null)"
            @drop.prevent="rowDraggable && onDrop(row)">

            <td v-for="(cell, idx) in row.getVisibleCells()" :key="cell.id"
                v-show="!api.getCollapsedColumns().has(idx)"
                :data-col-idx="idx"
                :class="cell.column.columnDef.meta?.cellClass"
                :style="cell.column.columnDef.meta?.width ? { width: cell.column.columnDef.meta.width, whiteSpace: cell.column.columnDef.meta.nowrap !== false ? 'nowrap' : undefined } : undefined">

                <!-- drag handle, only on first cell -->
                <span v-if="idx === 0 && rowDraggable" class="dms-drag-handle" @mousedown.stop @pointerdown.stop>
                    <i class="fa-solid fa-grip-vertical"></i>
                </span>

                <!-- +/- toggle, only on first cell when there are collapsed columns -->
                <span v-if="idx === 0 && api.getCollapsedColumns().size" class="dms-row-toggle" @click.stop="toggleRow(row.id)">
                    <i class="fa-solid"
                        :class="{
                            'fa-plus': !isOpen(row.id),
                            'fa-minus': isOpen(row.id),
                        }"></i>
                </span>

                <Cell :cell="cell" :registered-components-cells="registeredComponentsCells" />
            </td>
        </tr>

        <!-- Sub-row: collapsed cells shown vertically when expanded -->
        <tr v-if="api.getCollapsedColumns().size && isOpen(row.id)" :data-row-id="row.id" class="sub-row">
            <td :colspan="table.getAllColumns().length">
                <div v-for="(cell, idx) in row.getVisibleCells()" :key="cell.id"
                    v-show="api.getCollapsedColumns().has(idx)"
                    class="mb-1">
                    <strong>
                        <FlexRender :render="cell.column.columnDef.header ?? cell.column.id" :props="{}" />
                    </strong>:
                    <Cell :cell="cell" :registered-components-cells="registeredComponentsCells" />
                </div>
            </td>
        </tr>
    </template>
</template>

<script setup>
import { reactive, ref, watch } from 'vue'
import { FlexRender } from '@tanstack/vue-table'
import Cell from './cell.vue';

const props = defineProps({
    table: { type: Object, required: true },
    api: { type: Object, required: true },
    selectable: { type: Boolean, default: false },
    registeredComponentsCells: { type: Object, default: () => ({}) },
    rowDraggable: { type: Boolean, default: false },
})

const emit = defineEmits(['row-reordered'])

const dragSourceId = ref(null)
const dragOverId = ref(null)

function onDragStart(row) {
    dragSourceId.value = row.id
}

function onDragOver(row) {
    dragOverId.value = row.id
}

function onDrop(targetRow) {
    dragOverId.value = null
    const sourceId = dragSourceId.value
    const targetId = targetRow.id
    dragSourceId.value = null
    if (sourceId == null || sourceId === targetId) {
        return
    }
    const rows = props.table.getRowModel().rows
    emit('row-reordered', { rows: rows.map(r => r.original), sourceId, targetId })
}

const openRows = reactive({})      // which rows have their sub-row open
const lastClickedId = ref(null)    // anchor for shift-click range
const touchSelectMode = ref(false) // true after long press activates multi-select
let longPressTimer = null
let longPressHandled = false // prevents the click fired after a long press from acting
let lastPointerType = 'mouse'
let longPressStartX = 0
let longPressStartY = 0

function isOpen(id) { return !!openRows[id] }
function toggleRow(id) { openRows[id] = !openRows[id] }

// Exit touch select mode when selection is fully cleared
watch(() => props.table.getSelectedRowModel().rows.length, (count) => {
    if (count === 0) {
        touchSelectMode.value = false
        lastClickedId.value = null
    }
})

function handlePointerDown(event, row) {
    if (!props.selectable) return
    lastPointerType = event.pointerType
    if (event.pointerType !== 'touch') return

    longPressStartX = event.clientX
    longPressStartY = event.clientY

    // Long press (500ms) enters multi-select mode
    longPressTimer = setTimeout(() => {
        longPressHandled = true
        touchSelectMode.value = true
        props.table.setRowSelection({ [row.id]: true })
        lastClickedId.value = row.id
        longPressTimer = null
    }, 500)
}

function cancelLongPress(event) {
    if (!longPressTimer) return
    if (event) {
        const dx = event.clientX - longPressStartX
        const dy = event.clientY - longPressStartY
        if (dx * dx + dy * dy < 100) return // ignore jitter < 10px
    }
    clearTimeout(longPressTimer)
    longPressTimer = null
}

function handleRowClick(event, row) {
    if (!props.selectable || event.target.closest('a, button')) return

    if (lastPointerType === 'touch') {
        if (longPressHandled) { longPressHandled = false; return } // ignore synthetic click after long press
        if (touchSelectMode.value) {
            row.toggleSelected()
            lastClickedId.value = row.id
        }
        return
    }

    handleDesktopClick(event, row)
}

function handleDesktopClick(event, row) {
    const rows = props.table.getRowModel().rows
    const rowIds = rows.map(r => r.id)

    if (event.shiftKey && lastClickedId.value !== null) {
        const from = rowIds.indexOf(lastClickedId.value)
        const to = rowIds.indexOf(row.id)
        const [start, end] = [Math.min(from, to), Math.max(from, to)]
        const selection = {}
        if (event.ctrlKey || event.metaKey) { // Ctrl+Shift: preserve existing selection
            props.table.getSelectedRowModel().rows.forEach(r => { selection[r.id] = true })
        }
        rowIds.slice(start, end + 1).forEach(id => { selection[id] = true })
        props.table.setRowSelection(selection)
    } else if (event.ctrlKey || event.metaKey) {
        row.toggleSelected()
    } else {
        props.table.setRowSelection({ [row.id]: true })
    }

    lastClickedId.value = row.id
}
</script>
