<template>
    <div class="ghost-albums">
        <p v-if="isLoading" class="message">{{ t('groups.ghosts.loading') }}</p>
        <template v-else-if="results !== null">
            <div v-for="result in results" :key="result.module" class="ghost-module">
                <p class="ghost-module-name">{{ moduleLabel(result.module) }}</p>
                <p v-if="result.error !== undefined" class="ghost-module-error">{{ result.error }}</p>
                <p v-else-if="result.albums.length === 0" class="ghost-module-empty">{{ t('groups.ghosts.noAlbums') }}</p>
                <div v-else class="card-grid">
                    <button
                        v-for="(album, albumIndex) in result.albums"
                        :key="albumIndex"
                        type="button"
                        class="card-link ghost-card"
                        @click="openAlbum(album)"
                    >
                        <GroupCard :title="album.title" :subtitle="albumSubtitle(album)" fit="contain" />
                    </button>
                </div>
            </div>
        </template>
        <AppDialog
            v-if="openedAlbum !== null"
            v-model="isAlbumOpen"
            class="ghost-album-dialog"
            :title="openedAlbum.title"
        >
            <p class="ghost-album-line">{{ albumSubtitle(openedAlbum) }}</p>
            <GhostSongsPanel :album="openedAlbum" />
            <template #actions>
                <button type="button" class="btn btn-secondary" @click="isAlbumOpen = false">
                    {{ t('groups.ghosts.close') }}
                </button>
            </template>
        </AppDialog>
    </div>
</template>

<script setup>
import { ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';
import GhostSongsPanel from './GhostSongsPanel.vue';
import GroupCard from './GroupCard.vue';
import { listGhostAlbums } from '../api/ghosts.js';
import { moduleLabel } from '../i18n.js';
import { useToastStore } from '../stores/toasts.js';

//The albums of an artist the library does not have, as the modules that know discographies list them. One opens on the
//page itself, without a route of its own: its songs are all ghosts, to search and download as the ones of an album
const props = defineProps({
    artistId: { type: Number, required: true }
});

const { t } = useI18n();
const toasts = useToastStore();
//One answer per module as listGhostAlbums gives them; null before the first one
const results = ref(null);
const isLoading = ref(false);
const openedAlbum = ref(null);
const isAlbumOpen = ref(false);

watch(function () {
    return props.artistId;
}, loadAlbums, { immediate: true });

async function loadAlbums() {
    isLoading.value = true;
    results.value = null;
    try {
        const answer = await listGhostAlbums(props.artistId);
        results.value = answer.results;
    } catch (error) {
        toasts.showError(error);
    } finally {
        isLoading.value = false;
    }
}

function openAlbum(album) {
    openedAlbum.value = album;
    isAlbumOpen.value = true;
}

//Its year and its artists; the artist of the page among them
function albumSubtitle(album) {
    const parts = [];
    if (album.year !== null) {
        parts.push(String(album.year));
    }
    if (album.artists.length > 0) {
        parts.push(album.artists.join(', '));
    }
    return parts.join(' · ');
}
</script>
