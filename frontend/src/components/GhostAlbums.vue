<template>
    <div class="ghost-albums">
        <AppLoading v-if="isLoading" />
        <template v-else-if="results !== null">
            <div v-for="result in results" :key="result.module" class="ghost-module">
                <p class="ghost-module-name">{{ moduleLabel(result.module) }}</p>
                <p v-if="result.error !== undefined" class="ghost-module-error">{{ result.error }}</p>
                <p v-else-if="result.albums.length === 0" class="ghost-module-empty">
                    {{ t('groups.ghosts.noAlbums') }}
                </p>
                <div v-else class="card-grid">
                    <button
                        v-for="(album, albumIndex) in result.albums"
                        :key="albumIndex"
                        type="button"
                        class="card-link ghost-card"
                        :disabled="isCreating"
                        @click="createAlbum(album)"
                    >
                        <GroupCard :title="album.title" :subtitle="albumSubtitle(album)" fit="contain" />
                    </button>
                </div>
            </div>
        </template>
    </div>
</template>

<script setup>
import { ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import AppLoading from './AppLoading.vue';
import GroupCard from './GroupCard.vue';
import { listGhostAlbums } from '../api/ghosts.js';
import { moduleLabel } from '../i18n.js';
import { useAlbumsStore } from '../stores/library.js';
import { useToastStore } from '../stores/toasts.js';

//The albums of an artist the library does not have, as the modules that know discographies list them. The one opened is
//made an album of the library, empty, of the artist and with the ids of its module, and its page opens: its songs are
//then the ghosts of an album of the library
const props = defineProps({
    artistId: { type: Number, required: true }
});

const { t } = useI18n();
const router = useRouter();
const albums = useAlbumsStore();
const toasts = useToastStore();
//One answer per module as listGhostAlbums gives them; null before the first one
const results = ref(null);
const isLoading = ref(false);
//An album is being made: the cards wait, so a double click never makes two
const isCreating = ref(false);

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

async function createAlbum(album) {
    isCreating.value = true;
    let made = null;
    try {
        const saved = await albums.save([buildAlbumItem(album)]);
        made = saved[0];
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isCreating.value = false;
    }
    const target = {
        name: 'library-album',
        params: {
            id: made.id
        }
    };
    router.push(target);
}

//The album as its module gave it, without songs, of the artist of the page
function buildAlbumItem(album) {
    return {
        name: album.title,
        year: album.year,
        artist_ids: [props.artistId],
        external_ids: album.external_ids
    };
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
