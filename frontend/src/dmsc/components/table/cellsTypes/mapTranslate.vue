<template>
    <span :style="styleObj" class="d-flex align-items-center gap-2">
        <div v-if="colorToShow" class="ball rounded-circle" :style="{ backgroundColor: colorToShow }" />
        <i v-if="iconToShow" :class="iconToShow" />
        <span>{{ textToShow ?? raw }}</span>
    </span>
</template>

<script setup>
const props = defineProps({
    getValue: Function,
    textMap: { type: Object, default: () => ({}) },
    styleMap: { type: Object, default: () => ({}) },
})

const raw = props.getValue()
const rawArr = Array.isArray(raw) ? raw : [raw]

const textToShow = rawArr
    .map(v => (v != null && props.textMap[v]) ? props.textMap[v] : v)
    .filter(v => v != null)
    .join(', ') || null


let colorToShow = null
let iconToShow = null
let styleObj = {}

if (raw != null && props.styleMap[raw]) {
    const entry = props.styleMap[raw];
    if (typeof entry === 'string') {
        colorToShow = entry;
    } else {
        colorToShow = entry.color || null;
        iconToShow = entry.icon || null;
    }
}
</script>

<style scoped>
.ball {
    width: var(--dms-font-size);
    height: var(--dms-font-size);
}
</style>
