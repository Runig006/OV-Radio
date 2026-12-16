<template>
  <span :title="raw">{{ display }}</span>
</template>

<script setup>
const props = defineProps({
  getValue: {
    type: Function,
    required: true,
  },
  maxLength: {
    type: Number,
    default: 40,
  },
})

const raw = props.getValue() ?? ''
const display = typeof raw === 'string' && raw.length > props.maxLength ? raw.slice(0, props.maxLength) + '…' : raw
</script>