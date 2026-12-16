<template>
    <div class="dms-table-wrapper" ref="wrapper">
        <!-- Tooper -->
        <slot v-if="$slots.topper" name="topper" :api="api" :table="table" />
        <div v-else class="dms-table-topper">
            <TableButtons :api="api" :table="table" :actions="actions" />
        </div>

        <table class="dms-table">
            <!-- Header -->
            <slot v-if="$slots.header" name="header" :api="api" :table="table" />
            <thead v-else class="dms-table-header">
                <TableHeader :api="api" :table="table" />
            </thead>

            <!-- Body -->
            <tbody class="dms-table-body" :class="{ 'is-selectable': selectable }">
                <tr v-if="loading">
                    <td :colspan="table.getAllColumns().length">
                        <slot v-if="$slots.loading" name="loading" :api="api" :table="table" />
                        <div v-else class="loading">
                            <div class="pacman"></div>
                        </div>
                    </td>
                </tr>


                <tr v-else-if="table.getRowModel().rows.length === 0">
                    <td :colspan="table.getAllColumns().length" class="">
                        <slot v-if="$slots.noResult" name="noResult" :api="api" :table="table" />
                        <div v-else class="text-center">
                            {{ $t('actions.noResults') }}
                        </div>
                    </td>
                </tr>
                
                <template v-else>
                    <slot v-if="$slots.rows" name="rows" :api="api" :table="table" />
                    <TableBodyRows v-else :api="api" :table="table" :selectable="selectable" :registeredComponentsCells="registeredComponentsCells" :rowDraggable="rowDraggable" @row-reordered="emit('row-reordered', $event)" />
                </template>
            </tbody>
        </table>

        <!-- Footer -->
        <slot v-if="$slots.footer" name="footer" :api="api" :table="table" />
        <div v-else class="dms-table-footer d-flex flex-column flex-md-row align-items-center justify-content-between gap-1">
            <PageSizeSelect :api="api" :table="table" />
            <slot name="selection-bar" :api="api" :table="table">
                <TableSelectionBar :api="api" :table="table" :selectable="selectable" />
            </slot>
            <TablePagination :api="api" :table="table" :mode="paginationMode" />
        </div>
    </div>
</template>

<script setup>
import {
    useVueTable,
    getCoreRowModel,
    getSortedRowModel,
    getPaginationRowModel,
} from '@tanstack/vue-table'

import { computed, ref, watch, onMounted, onBeforeUnmount } from 'vue'
import TableHeader from './header.vue';
import TablePagination from './pagination.vue';
import PageSizeSelect from './pageSizeSelect.vue';
import TableButtons from './buttons.vue';
import TableBodyRows from './bodyRows.vue';
import TableSelectionBar from './selectionBar.vue';

import { sameArray, sameJSON } from '@doubledot/dmsc/js/utils.js'

const props = defineProps({
    data: { type: Array, required: true },
    columns: { type: Array, required: true },
    rowIdKey: { type: String, default: 'id' },
    ajax: { type: Boolean, default: false },
    loading: { type: Boolean, default: false },
    total: { type: Number, default: 0 },
    pageSizeOptions: {
        type: Array,
        default: () => [5, 10, 20, 50],
    },
    paginationMode: {
        type: String,
        default: "window",
    },
    actions: {
        type: Array,
        default: () => [],
    },
    selectable: {
        type: Boolean,
        default: false,
    },
    registeredComponentsCells: {
        type: Object,
        default: () => ({})
    },
    rowDraggable: {
        type: Boolean,
        default: false,
    },
    multiSort: {
        type: Boolean,
        default: false,
    },
})
const emit = defineEmits([
    'update:sorting',
    'update:pagination',
    'update:column-order',
    'update:column-visibility',
    'update:selection',
    'row-reordered',
])
let table;

//Status
const totalRows = computed(() => (props.ajax ? props.total : props.data.length));
const sorting = ref([])
const pagination = ref({
    pageIndex: 0,
    pageSize: props.pageSizeOptions[0] ?? 10,
})
const columnOrder = ref([]);
const columnVisibility = ref({})
const rowSelection = ref({})

//Variables for responsive
const wrapper = ref(null)
const collapsedColumns = ref(new Set());
let ro = null
let measureTimer = null
let lastAvailableWidth = 0
let hasMeasuredOnce = false

//The "custom" api
const api = {
    //Getters
    getSorting: () => sorting.value,
    getColumnOrder: () => columnOrder.value,
    getColumnVisibility: () => columnVisibility.value,

    getPageCount: () => {
        const size = pagination.value.pageSize || 1
        return Math.ceil(totalRows.value / size)
    },
    getPagination: () => pagination.value,
    getTotal: () => totalRows.value,
    getCurrentPageIndex: () => pagination.value.pageIndex,
    getPageSize: () => pagination.value.pageSize,
    getPageOptions: () => props.pageSizeOptions,

    getCollapsedColumns: () => collapsedColumns.value,

    // Selection
    getSelectedRows: () => table.getSelectedRowModel().rows,
    getSelectedCount: () => table.getSelectedRowModel().rows.length,
    clearSelection: () => {
        rowSelection.value = {}
        emit('update:selection', [])
    },

    //Pagination Helpers
    isValidPage: (pageIndex) => {
        const pageCount = api.getPageCount()
        return pageIndex >= 0 && pageIndex < pageCount
    },
    canGoToNextPage: () => {
        const pageCount = api.getPageCount()
        return pagination.value.pageIndex + 1 < pageCount
    },
    canGoToPrevPage: () => pagination.value.pageIndex > 0,

    //Pagination
    setPageSize: (size) => {
        const next = {
            ...pagination.value,
            pageSize: size,
            pageIndex: 0,
        }
        if (!sameJSON(pagination.value, next)) {
            pagination.value = next
            emit('update:pagination', pagination.value)
        }
    },
    setPageIndex: (index) => {
        const next = {
            ...pagination.value,
            pageIndex: index,
        }
        if (!sameJSON(pagination.value, next)) {
            pagination.value = next
            emit('update:pagination', pagination.value)
        }
    },
    setPagination: (next) => {
        const resolved = typeof next === 'function' ? next(pagination.value) : next
        if (!sameJSON(pagination.value, resolved)) {
            pagination.value = resolved
            emit('update:pagination', pagination.value)
        }
    },
    resetPagination: () => {
        const next = {
            pageIndex: 0,
            pageSize: props.pageSizeOptions[0] ?? 10,
        }
        if (!sameJSON(pagination.value, next)) {
            pagination.value = next
            emit('update:pagination', pagination.value)
        }
    },
    goToNextPage: () => {
        if (!api.canGoToNextPage()) return
        api.setPageIndex(pagination.value.pageIndex + 1)
    },
    goToPrevPage: () => {
        if (!api.canGoToPrevPage()) return
        api.setPageIndex(pagination.value.pageIndex - 1)
    },

    // sorting
    setSorting: (next) => {
        const resolved = typeof next === 'function' ? next(sorting.value) : next
        if (!sameArray(sorting.value, resolved)) {
            sorting.value = resolved
            emit('update:sorting', sorting.value)
        }
    },
    setSortingColumn: (columnId, desc = false, append = false) => {
        let next
        if (!append) {
            next = [{ id: columnId, desc }]
        } else {
            const others = sorting.value.filter((s) => s.id !== columnId)
            next = [...others, { id: columnId, desc }]
        }
        if (!sameArray(sorting.value, next)) {
            sorting.value = next
            emit('update:sorting', sorting.value)
        }
    },
    setToggleSortingColumn: (columnId, append = false) => {
        const current = sorting.value.find((s) => s.id === columnId)
        let newOrder
        if (!current) {
            newOrder = { id: columnId, desc: false }
        } else if (current.desc === false) {
            newOrder = { id: columnId, desc: true }
        } else {
            newOrder = null
        }

        let next
        if (!append) {
            next = newOrder ? [newOrder] : []
        } else {
            const others = sorting.value.filter((s) => s.id !== columnId)
            next = newOrder ? [...others, newOrder] : others
        }

        if (!sameArray(sorting.value, next)) {
            sorting.value = next
            emit('update:sorting', sorting.value)
        }
    },

    // column order
    setColumnOrder: (next) => {
        const resolved = typeof next === 'function' ? next(columnOrder.value) : next
        if (!sameArray(columnOrder.value, resolved)) {
            columnOrder.value = resolved
            emit('update:column-order', columnOrder.value)
        }
    },
    changeColumnOrder: (columnId, changeToColumnId) => {
        if (!columnOrder.value.length) {
            api.initColumnOrderIfEmpty()
        }

        const arr = [...columnOrder.value]
        const oldIndex = arr.indexOf(columnId)
        const newIndex = arr.indexOf(changeToColumnId)

        if (oldIndex === -1 || newIndex === -1) return

        const [moved] = arr.splice(oldIndex, 1)
        arr.splice(newIndex, 0, moved)

        if (!sameArray(columnOrder.value, arr)) {
            columnOrder.value = arr
            emit('update:column-order', columnOrder.value)
        }
    },
    initColumnOrderIfEmpty: () => {
        if (columnOrder.value.length === 0) {
            const next = table.getAllLeafColumns().map((c) => c.id)
            columnOrder.value = next
            emit('update:column-order', columnOrder.value)
        }
    },

    // Column visibility
    setColumnVisibility: (next) => {
        const resolved = typeof next === 'function' ? next(columnVisibility.value) : next

        if (!sameJSON(columnVisibility.value, resolved)) {
            columnVisibility.value = resolved
            emit('update:column-visibility', columnVisibility.value)
        }
    },
    setColumnVisible: (columnId, visible) => {
        const next = {
            ...columnVisibility.value,
            [columnId]: visible,
        }

        if (!sameJSON(columnVisibility.value, next)) {
            columnVisibility.value = next
            emit('update:column-visibility', columnVisibility.value)
        }
    },
    toggleColumnVisible: (columnId) => {
        const current = columnVisibility.value[columnId] ?? true
        const next = {
            ...columnVisibility.value,
            [columnId]: !current,
        }

        if (!sameJSON(columnVisibility.value, next)) {
            columnVisibility.value = next
            emit('update:column-visibility', columnVisibility.value)
        }
    },

    refreshLayout: () => {
        hasMeasuredOnce = false
        scheduleMeasure()
    },
}

//Convert columns
const normalizedColumns = computed(() => {
    return (props.columns || [])
        .map((col) => toTableColumn(col))
        .filter(Boolean)
})

function toTableColumn(col) {
    if (col.noTable === true) {
        return false;
    }

    //Original column
    if (col && (col.accessorKey || col.id) && col.header) {
        return col
    }

    //Mixed way
    if (!col.name) {
        return null
    }

    const base = {
        accessorKey: col.name,
        header: col.label || col.name,
    }

    if (!col.table) {
        return specialColumns(col, base)
    }

    let tableDef = {
        ...base,
        ...col?.table,
    }

    tableDef = specialColumns(col, tableDef);

    return tableDef;
}

function specialColumns(rawColumn, currentColumn) {
    switch (rawColumn?.type) {
        case 'select': {
            if (currentColumn?.meta?.props?.textMap != null) {
                return currentColumn;
            }
            const options = rawColumn.options || (rawColumn.form && rawColumn.form.options) || [];

            if (options.length == 0) {
                return currentColumn;
            }

            const textMapFromOptions = {}

            for (const opt of options) {
                const key =
                    opt.dataId ??
                    opt.value ??
                    opt.id ??
                    opt.name

                const label = opt.name ?? opt.label ?? opt.text ?? String(key);
                
                if (key == null || label == null) {
                    continue
                }

                textMapFromOptions[key] = label;
            }

            const prevMeta = currentColumn.meta || {}
            const prevProps = prevMeta.props || {}

            currentColumn = {
                ...currentColumn,
                meta: {
                    ...prevMeta,
                    type: 'maptranslate',
                    props: {
                        ...prevProps,
                        textMap: {
                            ...(prevProps.textMap || {}),
                            ...textMapFromOptions,
                        },
                    },
                },
            }
        }
    }

    return currentColumn;
}

//The table object
table = useVueTable({
    enableSorting: true,
    isMultiSortEvent: () => props.multiSort,
    get data() {
        return props.data
    },
    get columns() {
        return normalizedColumns.value;
    },
    get pageCount() {
        return api.getPageCount();
    },
    getRowId: (row) => {
        const val = props.rowIdKey.split('.').reduce((subRow, key) => (subRow && subRow[key] != null ? subRow[key] : undefined), row)
        return val != null ? String(val) : undefined
    },

    manualPagination: props.ajax,
    manualSorting: props.ajax,

    state: {
        get sorting() {
            return sorting.value
        },
        get pagination() {
            return pagination.value
        },
        get columnOrder() {
            return columnOrder.value
        },
        get columnVisibility() {
            return columnVisibility.value
        },
        get rowSelection() {
            return rowSelection.value
        },
    },
    onPaginationChange: updater => {
        api.setPagination(updater)
    },
    onSortingChange: (updater) => {
        api.setSorting(updater)
    },
    onColumnVisibilityChange: (updater) => {
        api.setColumnVisibility(updater)
    },
    onRowSelectionChange: (updater) => {
        rowSelection.value = typeof updater === 'function' ? updater(rowSelection.value) : updater
        emit('update:selection', table.getSelectedRowModel().rows)
    },

    enableRowSelection: () => props.selectable,

    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
})

//Events
onMounted(() => {
    ro = new ResizeObserver(() => scheduleMeasure())
    if (wrapper.value) {
        ro.observe(wrapper.value)
    }
})

onBeforeUnmount(() => {
    ro?.disconnect()
})

//Responsive. It can be improve...
function scheduleMeasure() {
    if (measureTimer) {
        clearTimeout(measureTimer)
    }
    const delay = hasMeasuredOnce ? 1024 : 100
    measureTimer = setTimeout(() => requestAnimationFrame(() => doMeasure()), delay)
}

function doMeasure() {
    const el = wrapper.value
    if (!el) {
        return
    }
    const tableEl = el.querySelector('table')
    if (!tableEl) {
        return
    }

    const available = el.clientWidth + 50; //Look...i don't understand WHY is so...picky
    if (!available || available < 50) {
        return
    }

    const isWider = available > lastAvailableWidth
    lastAvailableWidth = available

    const headers = [...tableEl.querySelectorAll('thead th')]
    let used = 0
    const next = new Set()

    headers.forEach((th) => {
        const colIdx = parseInt(th.dataset.colIdx)
        const w = th.offsetWidth || 0
        used += w
        if (used > available) {
            next.add(isNaN(colIdx) ? -1 : colIdx)
        }
    })

    // Only expand (show more columns) if the container genuinely got wider.
    // This prevents the oscillation loop where hiding columns causes a re-measure
    // that immediately un-hides them because the remaining columns grew to fill the space.
    if (next.size < collapsedColumns.value.size && !isWider) {
        return
    }

    hasMeasuredOnce = true
    collapsedColumns.value = next
}

//Watchers
watch(() => props.columns, () => scheduleMeasure(), { deep: true });

defineExpose({
    table,
    sorting,
    pagination,
    columnOrder,
    rowSelection,
    api,
})
</script>