<template>
    <p class="app-loading" role="status">
        <span class="ov-ring" aria-hidden="true"></span>
        {{ text === '' ? t('app.loading') : text }}
    </p>
</template>

<script setup>
import { useI18n } from 'vue-i18n';

//What shows while a page, a list or a dialog waits for its data: the ring of the busy buttons and one text, the same
//"Loading…" everywhere unless the wait has a text of its own
defineProps({
    text: { type: String, default: '' },
});

const { t } = useI18n();
</script>
