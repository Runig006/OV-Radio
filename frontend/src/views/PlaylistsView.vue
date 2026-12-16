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

        <p v-if="playlists.error !== null" class="message error">
            {{ getApiErrorText(playlists.error) }}
        </p>
        <p v-else-if="playlists.isLoaded && playlists.rows.length === 0" class="message">
            {{ t('app.playlists.empty') }}
        </p>
        <div v-else-if="playlists.isLoaded" class="card-grid">
            <RouterLink
                v-for="playlist in playlists.rows"
                :key="playlist.id"
                :to="{ name: 'playlist', params: { id: playlist.id } }"
                class="card-link"
            >
                <GroupCard :title="playlist.name" :subtitle="getSubtitle(playlist)">
                    <template #picture>
                        <span class="discs">
                            <span
                                v-for="shell in getShells(playlist.id)"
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
import { onMounted } from 'vue';
import { useI18n } from 'vue-i18n';
import GroupCard from '../components/GroupCard.vue';
import { useAuthStore } from '../stores/auth.js';
import { usePlaylistsStore } from '../stores/library.js';
import { getApiErrorText } from '../errorTexts.js';

//Discs in the picture of a playlist: it has no picture of its own
const DISCS = 4;

const { t } = useI18n();
const auth = useAuthStore();
const playlists = usePlaylistsStore();

//The error stays in the store, where the page shows it
onMounted(function () {
    playlists.load(false, false).catch(function () {});
});

//The shell classes of its discs, from the eight of the palette: the same ones for the same playlist
function getShells(playlistId) {
    const shells = [];
    for (let index = 0; index < DISCS; index++) {
        shells.push('ov-shell-' + ((playlistId + index) % 8));
    }
    return shells;
}

function getSubtitle(playlist) {
    return t('app.library.total', { total: playlist.song_count }, playlist.song_count);
}
</script>
