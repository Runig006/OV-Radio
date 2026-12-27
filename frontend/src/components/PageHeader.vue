<template>
    <div class="header">
        <!-- What goes before the title: a back key, a cover -->
        <slot name="before"></slot>
        <h1 class="title" :title="title">{{ title }}</h1>
        <span v-if="total !== null" class="total">{{ total }}</span>
        <!-- What goes after the count: what is going on, a tag -->
        <slot name="note"></slot>
        <div v-if="$slots.actions !== undefined" class="actions">
            <slot name="actions"></slot>
        </div>
    </div>
</template>

<script setup>
//The head of a page: its title, the count of what it shows and its keys at the end of the line. The page styles it
defineProps({
    //Already translated by the page
    title: {
        type: String,
        required: true
    },
    //The count, already a text; null shows none
    total: {
        type: String,
        default: null
    }
});
</script>
