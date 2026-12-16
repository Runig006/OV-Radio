<template>
    <div class="app" :class="{ 'has-selection': selection.isActive }">
        <AppHeader v-if="auth.user !== null" />
        <main class="main">
            <RouterView />
        </main>
        <SongWindow v-if="auth.user !== null" />
        <SelectionBar v-if="auth.user !== null" />
    </div>
</template>

<script setup>
import { watch } from 'vue';
import AppHeader from './components/AppHeader.vue';
import SongWindow from './components/SongWindow.vue';
import SelectionBar from './components/SelectionBar.vue';
import { useAuthStore } from './stores/auth.js';
import { useSongSelectionStore } from './stores/songSelection.js';
import { useWsStore } from './stores/ws.js';

const auth = useAuthStore();
const selection = useSongSelectionStore();
const ws = useWsStore();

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
