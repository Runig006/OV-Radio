<template>
    <div ref="sentinel" class="infinite-scroll">
        <span v-if="loading && !isRefreshing" class="ov-ring" aria-hidden="true"></span>
    </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue';

//Put at the end of a list: asks for more while it is near the screen. Knows nothing about what the list holds
const props = defineProps({
    //Nothing left to load, or an error to show first
    disabled: { type: Boolean, default: false },
    loading: { type: Boolean, default: false },
    //The read under way reads again the rows already shown: nothing new comes at the end, so no ring
    isRefreshing: { type: Boolean, default: false },
    //How far below the screen it starts asking
    rootMargin: { type: String, default: '600px' }
});
const emit = defineEmits(['load-more']);

const sentinel = ref(null);
let observer = null;
let isNearScreen = false;

onMounted(startObserving);
onBeforeUnmount(stopObserving);
//A short stretch leaves the sentinel on screen and the observer does not fire again: ask once it is free
watch(function () {
    return [props.disabled, props.loading];
}, askIfNear);

function startObserving() {
    observer = new IntersectionObserver(onIntersection, { rootMargin: props.rootMargin });
    observer.observe(sentinel.value);
}

function stopObserving() {
    if (observer !== null) {
        observer.disconnect();
    }
}

function onIntersection(entries) {
    isNearScreen = entries[0].isIntersecting;
    askIfNear();
}

function askIfNear() {
    if (isNearScreen && !props.disabled && !props.loading) {
        emit('load-more');
    }
}
</script>
