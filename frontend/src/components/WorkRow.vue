<template>
    <li class="work">
        <span class="lcd-tag">{{ t('radio.works.types.' + work.type) }}</span>
        <span class="what">{{ whatText }}</span>
        <span v-if="whenText !== null" class="when">{{ whenText }}</span>
        <span v-if="attemptsText !== null" class="attempts">{{ attemptsText }}</span>
        <!-- What goes under it: its last line, its error -->
        <slot></slot>
    </li>
</template>

<script setup>
import { useI18n } from 'vue-i18n';

//One work of the works page: its type, what it is about, when and its tries; the texts come already made
defineProps({
    work: {
        type: Object,
        required: true
    },
    whatText: {
        type: String,
        required: true
    },
    whenText: {
        type: String,
        default: null
    },
    attemptsText: {
        type: String,
        default: null
    }
});

const { t } = useI18n();
</script>
