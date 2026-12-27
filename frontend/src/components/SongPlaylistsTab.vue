<template>
    <div class="tab-playlists">
        <AppLoading v-if="listing.total === null && listing.error === null" />
        <StateMessage v-else-if="listing.total === 0" :text="t('app.songWindow.noPlaylists')" is-inline />
        <template v-else>
            <router-link
                v-for="playlist in rows"
                :key="playlist.id"
                :to="{ name: 'playlist', params: { id: playlist.id } }"
                class="playlist-row"
                @click="emit('leave')"
            >
                {{ playlist.name }}
            </router-link>
        </template>
        <ListingScroll :listing-key="SONG_PLAYLISTS_KEY" is-inline />
    </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n';
import AppLoading from './AppLoading.vue';
import ListingScroll from './ListingScroll.vue';
import StateMessage from './StateMessage.vue';
import { useListing } from '../composables/useListing.js';

//The listing of the playlists the song is in
const SONG_PLAYLISTS_KEY = 'song-playlists';

//The playlists tab of the song window: read while it is shown. leave is a playlist opened, the window goes
const props = defineProps({
    songId: {
        type: Number,
        required: true
    }
});
const emit = defineEmits(['leave']);

const { t } = useI18n();

const { listing, rows } = useListing(SONG_PLAYLISTS_KEY, 'playlists', function () {
    return {
        filters: {
            song_id: props.songId
        },
        sort: 'name'
    };
});
</script>
