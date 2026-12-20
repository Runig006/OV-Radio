<template>
    <div class="app" :class="{ 'has-selection': selection.isActive }">
        <AppHeader v-if="auth.user !== null" />
        <!-- Every page in three columns: the left side, only on a page whose route has meta.leftSide (the page sends
             its component there), the page in the center, and the right side with the songs picked over the panel of
             the open song -->
        <div class="workspace">
            <aside v-if="hasLeftSide" id="left-side" class="left-side"></aside>
            <main class="main">
                <RouterView />
            </main>
            <aside v-if="auth.user !== null" class="right-side">
                <SelectionBar />
                <SongWindow />
            </aside>
        </div>
        <ToastStack />
    </div>
</template>

<script setup>
import { computed, watch } from 'vue';
import { useRoute } from 'vue-router';
import AppHeader from './components/AppHeader.vue';
import SongWindow from './components/SongWindow.vue';
import SelectionBar from './components/SelectionBar.vue';
import ToastStack from './components/ToastStack.vue';
import { useAuthStore } from './stores/auth.js';
import { useSongSelectionStore } from './stores/songSelection.js';
import { useWsStore } from './stores/ws.js';

const auth = useAuthStore();
const selection = useSongSelectionStore();
const ws = useWsStore();
const route = useRoute();

const hasLeftSide = computed(function () {
    return auth.user !== null && route.meta.leftSide === true;
});

//The WS lives as long as the session
watch(function () {
    return auth.can('library.view');
}, function (canListen) {
    if (canListen) {
        ws.connect();
    } else {
        ws.disconnect();
    }
}, { immediate: true });
</script>
