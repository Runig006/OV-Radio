<template>
    <tr>
        <template v-for="(column, idx) in table.getAllLeafColumns()" :key="column.id">
            <th v-if="column.getIsVisible() && api.getCollapsedColumns().has(idx) == false"
                :data-col-idx="idx"
                :style="column.columnDef.size !== undefined ? { width: column.columnDef.size} : undefined">
                <div 
                    draggable="true"
                    @dragstart="onDragStart(column.id)"
                    @dragover.prevent
                    @drop="onDrop(column.id)"
                    
                    @click="canSort(column) && onToggleSort(column, $event)">
                    <FlexRender :render="column.columnDef.header" :props="{}" />
                    <div class="order-icons" v-if="canSort(column)">
                        <i
                            class="fa-solid fa-sort-up"
                            :class="{ 'is-idle': !isSortedAsc(column) }"
                        ></i>
                        <i
                            class="fa-solid fa-sort-down"
                            :class="{ 'is-idle': !isSortedDesc(column) }"
                        ></i>
                    </div>
                </div>
            </th>
        </template>
    </tr>
</template>

<script setup>
import { FlexRender } from '@tanstack/vue-table'
import { computed, ref, watch, onMounted, onBeforeUnmount, nextTick,reactive } from 'vue'

const props = defineProps({
    api: { 
        type: Object, 
        required: true 
    },
    table: {
        type: Object, 
        required: true 
    }
})

const draggingColID = ref(null);

//Helpers
function canSort(column) {
    if (typeof column.getCanSort === 'function') {
        return column.getCanSort()
    }
    if (column.columnDef && typeof column.columnDef.enableSorting === 'boolean') {
        return column.columnDef.enableSorting
    }
    return true
}

function isSortedAsc(column) {
    const found = props.api.getSorting().find((s) => s.id === column.id)
    return found?.desc === false
}
function isSortedDesc(column) {
    const found = props.api.getSorting().find((s) => s.id === column.id)
    return found?.desc === true
}

function onToggleSort(column, event) {
    props.api.setToggleSortingColumn(column.id, event?.shiftKey ?? false);
}

function onDragStart(colID) {
  draggingColID.value = colID
}

function onDrop(targetID) {
    if(draggingColID.value != null && draggingColID.value != targetID){
        props.api.changeColumnOrder(draggingColID.value, targetID);
    }
    draggingColID.value = null;
}
</script>

<style scoped>
/* Free solid icons only: the arrow that is not the active sort is dimmed instead of drawn as a regular (Pro) one */
.order-icons .is-idle {
    opacity: 0.35;
}
</style>