<template>
    <component v-if="resolvedComp" :is="resolvedComp" v-bind="mergedProps" />
    <FlexRender v-else :render="col.cell" :props="ctx" />
</template>

<script setup>
import { computed } from 'vue'
import { FlexRender } from '@tanstack/vue-table'

const cellsModules = import.meta.glob('./cellsTypes/*.vue', { eager: true })
const baseRegistered = Object.fromEntries(
    Object.entries(cellsModules).map(([path, mod]) => {
        const name = path.split('/').pop().replace('.vue', '')
        return [name.toLowerCase(), mod.default]
    })
)

const props = defineProps({
    cell: {
        type: Object,
        required: true,
    },
    registeredComponentsCells: {
        type: Object,
        default: () => ({}),
    },
})

const col = computed(() => props.cell.column.columnDef)
const ctx = computed(() => props.cell.getContext())

const resolvedComp = computed(() => {
    const type = col.value?.meta?.type
    if (!type) {
        return null
    }
    return props.registeredComponentsCells[type] || baseRegistered[type] || null
});

const mergedProps = computed(() => {
    return {
        ...ctx.value,
        ...(col.value?.meta?.props || {}),
    }
})

</script>
