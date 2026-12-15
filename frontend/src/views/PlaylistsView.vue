<template>
    <section class="page playlists-view container-xxl">
        <div class="header">
            <h1 class="title">{{ t('app.playlists.title') }}</h1>
            <div v-if="auth.can('playlists.manage')" class="actions">
                <RouterLink :to="{ name: 'playlist-new' }" class="btn btn-primary">
                    <i class="fa-solid fa-plus"></i> {{ t('app.playlists.new') }}
                </RouterLink>
            </div>
        </div>

        <p v-if="error !== null" class="message error">
            {{ getApiErrorText(error) }}
        </p>
        <p v-else-if="playlists.playlistIds !== null && playlists.playlistIds.length === 0" class="message">
            {{ t('app.playlists.empty') }}
        </p>
        <div v-else-if="playlists.playlistIds !== null" class="card-grid">
            <RouterLink
                v-for="playlistId in playlists.playlistIds"
                :key="playlistId"
                :to="{ name: 'playlist', params: { id: playlistId } }"
                class="card-link"
            >
                <GroupCard
                    :title="playlists.playlistsById[playlistId].name"
                    :subtitle="getSubtitle(playlists.playlistsById[playlistId])"
                >
                    <template #picture>
                        <span class="discs">
                            <span
                                v-for="shell in getShells(playlistId)"
                                :key="shell"
                                class="pocket"
                                :class="shell"
                            >
                                <span class="ov-record"></span>
                            </span>
                        </span>
                    </template>
                </GroupCard>
            </RouterLink>
        </div>
    </section>
</template>

<script setup>
import { onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import GroupCard from '../components/GroupCard.vue';
import { useAuthStore } from '../stores/auth.js';
import { usePlaylistsStore } from '../stores/playlists.js';
import { getApiErrorText } from '../errorTexts.js';

//Discs in the picture of a playlist: it has no picture of its own
const DISCS = 4;

const { t } = useI18n();
const auth = useAuthStore();
const playlists = usePlaylistsStore();
const error = ref(null);

onMounted(load);

async function load() {
    try {
        await playlists.loadPlaylists();
    } catch (loadError) {
        error.value = loadError;
        throw loadError;
    }
}

//The shell classes of its discs, from the eight of the palette: the same ones for the same playlist
function getShells(playlistId) {
    const shells = [];
    for (let index = 0; index < DISCS; index++) {
        shells.push('ov-shell-' + ((playlistId + index) % 8));
    }
    return shells;
}

function getSubtitle(playlist) {
    if (playlist.synced_at === null) {
        return t('app.playlists.syncing');
    }
    return t('app.library.total', { total: playlist.song_count }, playlist.song_count);
}
</script>
