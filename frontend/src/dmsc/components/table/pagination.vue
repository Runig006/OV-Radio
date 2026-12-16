<template>
    <div class="dms-table-paginator" :data-mode="mode">
        <div v-if="mode !== 'simple'" :disabled="!api.canGoToPrevPage()" @click="api.setPageIndex(0)" class="btn btn-secondary">
            <i class="fa-solid fa-backward-step"></i>
        </div>
        <div :disabled="!api.canGoToPrevPage()" @click="api.goToPrevPage()" class="btn btn-secondary">
            <i class="fa-solid fa-arrow-left"></i>
        </div>

        <template v-if="mode === 'simple' || mode === 'full'">
            <span class="mx-2">{{ api.getCurrentPageIndex() + 1 }} / {{  api.getPageCount() }}</span>
        </template>

        <template v-else-if="mode === 'window'">
            <div v-for="page in windowPages" :key="page" 
                :class="['btn btn-secondary', { active: page === api.getCurrentPageIndex() + 1 }]"
                @click="api.setPageIndex(page - 1)">
                {{ page }}
            </div>
        </template>

        <template v-else-if="mode === 'input'">
            <span class="pagination-input">
                <NumberInput name="page" :min="1" :max="api.getPageCount()" :modelValue="api.getCurrentPageIndex() + 1" @input="onInput"/>
                <span>| {{ api.getPageCount() }}</span>
            </span>
        </template>
        
        <div :disabled="!api.canGoToNextPage()" @click="api.goToNextPage()" class="btn btn-secondary">
            <i class="fa-solid fa-arrow-right"></i>
        </div>
        <div div v-if="mode !== 'simple'" :disabled="!api.canGoToNextPage()" @click="api.setPageIndex(api.getPageCount() - 1)" class="btn btn-secondary">
            <i class="fa-solid fa-forward-step"></i>
        </div>
        <span class="page-stat ms-3">
            {{ rangeStart }}–{{ rangeEnd }} {{ $t('fields.total') }}: {{ api.getTotal() }}
        </span>
    </div>
</template>

<script setup>
import { computed } from 'vue'
import NumberInput from '@doubledot/dmsc/components/form/inputs/numberInput.vue';

const props = defineProps({
    api: {
        type: Object,
        required: true,
    },
    mode: {
        type: String,
        default: 'window', // 'simple' | 'full' | 'window' | 'input'
    },
    windowSize: {
        type: Number,
        default: 5,
    },
})

const rangeStart = computed(() => (props.api.getCurrentPageIndex() * props.api.getPageSize()) + 1)
const rangeEnd = computed(() => {
  const end = (props.api.getCurrentPageIndex() + 1) * props.api.getPageSize()
  return end > props.api.getTotal() ? props.api.getTotal() : end
})

const windowPages = computed(() => {
    const curr = props.api.getCurrentPageIndex();
    const total = props.api.getPageCount();
    const half = Math.floor(props.windowSize / 2);

    let start = curr - half;
    let end = curr + half;

    if (start < 1) {
        end += 1 - start
        start = 1
    }
    if (end > total) {
        start -= end - total
        end = total
    }
    if (start < 1) {
        start = 1
    }

    const pages = []
    for (let i = start; i <= end; i++) {
        pages.push(i)
    }

    return pages
})

function onInput(e) {
    const val = Number(e.target.value)
    if (!Number.isNaN(val) && val >= 1 && val <= props.api.getPageCount()) {
        props.api.setPageIndex(val - 1)
    } else {
        e.target.value = props.api.getCurrentPageIndex();
    }
}
</script>