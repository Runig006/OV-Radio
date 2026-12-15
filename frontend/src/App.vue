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
import { useEventsStore } from './stores/events.js';
import { useSongSelectionStore } from './stores/songSelection.js';

const auth = useAuthStore();
const events = useEventsStore();
const selection = useSongSelectionStore();

//The events socket lives as long as somebody is logged in
watch(() => auth.user, toggleEvents, { immediate: true });

function toggleEvents(user) {
    if (user === null) {
        events.disconnect();
    } else {
        events.connect();
    }
}
</script>
