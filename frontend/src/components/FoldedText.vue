<template>
    <pre
        ref="box"
        class="folded-text"
        :class="{ long: isLong, open: isOpen }"
        :role="isLong ? 'button' : null"
        :tabindex="isLong ? 0 : null"
        :aria-expanded="isLong ? isOpen : null"
        :title="isLong && !isOpen ? t('app.showWhole') : null"
        @click="toggle"
        @keydown.enter.prevent="toggle"
    >{{ text }}</pre>
</template>

<script setup>
import { nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

//A text in one line, cut with an ellipsis; when it does not fit, or has more than one line, a click opens it whole and
//another closes it. Used for the last error of a work and the message of a log entry, which may be a whole traceback
const props = defineProps({
    text: { type: String, required: true },
});

const { t } = useI18n();
const box = ref(null);
const isOpen = ref(false);
const isLong = ref(false);
let observer = null;

//Measured closed only: open, the text always fits
function measure() {
    if (isOpen.value) {
        return;
    }
    isLong.value = props.text.includes('\n') || box.value.scrollWidth > box.value.clientWidth;
}

async function toggle() {
    if (!isLong.value) {
        return;
    }
    isOpen.value = !isOpen.value;
    await nextTick();
    measure();
}

watch(function () {
    return props.text;
}, async function () {
    await nextTick();
    measure();
});

onMounted(function () {
    observer = new ResizeObserver(measure);
    observer.observe(box.value);
    measure();
});

onUnmounted(function () {
    observer.disconnect();
});
</script>
