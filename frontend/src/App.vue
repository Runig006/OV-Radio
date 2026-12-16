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
import AppHeader from './components/AppHeader.vue';
import SongWindow from './components/SongWindow.vue';
import SelectionBar from './components/SelectionBar.vue';
import { useAuthStore } from './stores/auth.js';
import { useSongSelectionStore } from './stores/songSelection.js';

const auth = useAuthStore();
const selection = useSongSelectionStore();
</script>
