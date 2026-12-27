<template>
    <div class="app" :class="{ 'has-selection': selection.isActive }">
        <AppHeader v-if="hasSession" />
        <!-- Every page in three columns: the left side, only on a page whose route has meta.leftSide (the page sends
             its component there), the page in the center, and the right side with the songs picked over the panel of
             the open song -->
        <div class="workspace">
            <aside v-if="hasLeftSide" id="left-side" class="left-side"></aside>
            <main class="main">
                <RouterView />
            </main>
            <aside v-if="hasSession" class="right-side">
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

//The page of a party has no header, no sides and no socket, even for a user that is logged in: it is the page of a
//guest
const isParty = computed(function () {
    return route.meta.isParty === true;
});

const hasSession = computed(function () {
    return auth.user !== null && !isParty.value;
});

const hasLeftSide = computed(function () {
    return hasSession.value && route.meta.leftSide === true;
});

//The WS lives as long as the session
watch(function () {
    return auth.can('library.view') && !isParty.value;
}, function (canListen) {
    if (canListen) {
        ws.connect();
    } else {
        ws.disconnect();
    }
}, { immediate: true });
</script>
