<template>
    <div class="app" :class="{ 'has-selection': selection.isActive }">
        <AppHeader v-if="hasSession" />
        <!-- Every page in three columns: the left side, only on a page whose route has meta.leftSide (the page sends
             its component there), the page in the center, and the right side with the songs picked over the panel of
             the open song; a page that never opens one goes without it -->
        <div class="workspace">
            <aside v-if="hasLeftSide" id="left-side" class="left-side"></aside>
            <main class="main">
                <RouterView />
            </main>
            <aside v-if="hasRightSide" class="right-side">
                <SelectionBar />
                <SongWindow />
            </aside>
        </div>
        <ToastStack />
        <RadioListener v-if="hasSession" />
    </div>
</template>

<script setup>
import { computed, watch } from 'vue';
import { useRoute } from 'vue-router';
import AppHeader from './components/AppHeader.vue';
import RadioListener from './components/RadioListener.vue';
import SongWindow from './components/SongWindow.vue';
import SelectionBar from './components/SelectionBar.vue';
import ToastStack from './components/ToastStack.vue';
import { useAuthStore } from './stores/auth.js';
import { useSongSelectionStore } from './stores/songSelection.js';
import { useSongWindowStore } from './stores/songWindow.js';
import { useWsStore } from './stores/ws.js';

const auth = useAuthStore();
const selection = useSongSelectionStore();
const songWindow = useSongWindowStore();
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

//A page with meta.rightSide false goes without it, unless songs picked or a song open come from the page before
const hasRightSide = computed(function () {
    if (!hasSession.value) {
        return false;
    }
    if (route.meta.rightSide !== false) {
        return true;
    }
    return selection.isActive || songWindow.songId !== null;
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
