<template>
    <!-- Holds the place of the expanded header in the flow, so the page does not move when the header turns compact -->
    <div class="app-header-space" :style="{ height: spacerHeight + 'px' }"></div>
    <!-- The header is fixed at the top; compact once the page has scrolled at all -->
    <header ref="headerEl" class="app-header" :class="{ compact: isCompact }">
        <div class="lcd">
            <div class="top">
                <span class="logo">{{ t('app.title') }}</span>

                <div class="status">
                    <svg
                        class="disc"
                        :class="{ spin: events.isConnected }"
                        viewBox="0 0 16 16"
                        aria-hidden="true"
                    >
                        <path d="M8 0a8 8 0 1 0 .01 0zM8 5.5a2.5 2.5 0 1 1-.01 0z" fill="currentColor" fill-rule="evenodd"></path>
                        <path class="disc-hub" d="M8 5L11 1.5M8 11L5 14.5" stroke-width="1.6"></path>
                    </svg>
                    <span>{{ t('app.header.live') }}</span>
                    <span class="state" :title="connectionTitle">{{ connectionText }}</span>
                </div>

                <div class="account">
                    <RouterLink :to="{ name: 'profile' }" class="user" :title="t('app.profile.title')">
                        <i class="fa-solid fa-user"></i> {{ auth.user.name }}
                    </RouterLink>
                    <button type="button" class="logout" @click="logout">
                        {{ t('app.logout') }}
                    </button>
                </div>
            </div>

            <nav :aria-label="t('app.header.sections')" class="nav">
                <div class="slots">
                    <span class="cursor" :class="cursorClass" aria-hidden="true"></span>
                    <RouterLink
                        v-for="(section, index) in sections"
                        :key="section.key"
                        :to="{ name: section.route }"
                        class="section"
                        :class="{ activated: index === activeIndex }"
                        :aria-current="index === activeIndex ? 'page' : null"
                        :aria-label="t(section.label)"
                    >
                        <svg class="icon" viewBox="0 0 8 8" shape-rendering="crispEdges" aria-hidden="true">
                            <path :d="section.path"></path>
                        </svg>
                        <span class="label">{{ t(section.label) }}</span>
                    </RouterLink>
                </div>
            </nav>
        </div>
    </header>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import { PIXEL_ICONS, toPixelPath } from '../pixelIcons.js';
import { useAdditionsStore } from '../stores/additions.js';
import { useAuthStore } from '../stores/auth.js';
import { useAlbumsStore, useArtistsStore, useGenresStore, useSongsStore } from '../stores/entities.js';
import { useEventsStore } from '../stores/events.js';
import { useListingsStore } from '../stores/listings.js';
import { useLogsStore } from '../stores/logs.js';
import { usePlaylistsStore } from '../stores/playlists.js';
import { useModulesStore } from '../stores/modules.js';
import { useSettingsStore } from '../stores/settings.js';
import { useUsersStore } from '../stores/users.js';
import { useWorkersStore } from '../stores/workers.js';

//The sections of the LCD in the order of the screen: the route each one opens, and the section its pages carry in meta
const SECTIONS = [
    { key: 'songs', route: 'library-songs', label: 'app.nav.songs', icon: 'note' },
    { key: 'artists', route: 'library-artists', label: 'app.nav.artists', icon: 'person' },
    { key: 'albums', route: 'library-albums', label: 'app.nav.albums', icon: 'disc' },
    { key: 'genres', route: 'library-genres', label: 'app.nav.genres', icon: 'tag' },
    { key: 'playlists', route: 'playlists', label: 'app.nav.playlists', icon: 'list' },
    { key: 'add', route: 'add', label: 'app.nav.add', icon: 'plus' },
    { key: 'settings', route: 'settings', label: 'app.nav.settings', icon: 'sliders' }
];

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const events = useEventsStore();
const listings = useListingsStore();
const playlists = usePlaylistsStore();
const songs = useSongsStore();
const artists = useArtistsStore();
const albums = useAlbumsStore();
const genres = useGenresStore();
const settings = useSettingsStore();
const modules = useModulesStore();
const logs = useLogsStore();
const users = useUsersStore();
const additions = useAdditionsStore();
const workers = useWorkersStore();

//Each section with the pixel path of its icon
const sections = SECTIONS.map(function (section) {
    return { ...section, path: toPixelPath(PIXEL_ICONS[section.icon]) };
});

//Which section the screen is on: the section in the meta of its route, so the subviews and the settings pages count; -1 on none
const activeIndex = computed(function () {
    return sections.findIndex(function (section) {
        return section.key === route.meta.section;
    });
});

//The cursor is drawn by a class per place: the LCD has no room for a style computed on the fly
const cursorClass = computed(function () {
    if (activeIndex.value < 0) {
        return 'off';
    }
    return 'slot-' + activeIndex.value;
});

const connectionText = computed(function () {
    return events.isConnected ? t('app.header.connected') : t('app.header.disconnected');
});

const connectionTitle = computed(function () {
    return events.isConnected ? t('app.connection.on') : t('app.connection.off');
});

//The expanded height of the header: the spacer copies it, so it is stored only while the header is expanded and settled
const spacerHeight = ref(0);

const headerEl = ref(null);

//True once the page has scrolled at all: the header shows only its buttons
const isCompact = ref(false);

//True for a moment after the header changes state, so the sizes in between the two states are not stored
let moving = false;
let movingTimer = null;
let resizeObserver = null;

//Stores the height of the expanded header in the spacer; nothing while compact or while changing
function measureHeader() {
    if (isCompact.value) {
        return;
    }
    if (moving) {
        return;
    }
    if (headerEl.value === null) {
        return;
    }
    spacerHeight.value = headerEl.value.offsetHeight;
}

//Marks the header as changing and stores its expanded size once the 200ms transition is over
function settleHeader() {
    moving = true;
    clearTimeout(movingTimer);
    movingTimer = setTimeout(function () {
        moving = false;
        measureHeader();
    }, 220);
}

//Compact as soon as the page leaves its top; the spacer keeps the place, so nothing under the header moves
function followScroll() {
    const compact = window.scrollY > 0;
    if (compact === isCompact.value) {
        return;
    }
    isCompact.value = compact;
    settleHeader();
}

//The expanded height is known from the first frame; then its size and the scroll are followed
onMounted(function () {
    measureHeader();
    resizeObserver = new ResizeObserver(measureHeader);
    resizeObserver.observe(headerEl.value);
    window.addEventListener('scroll', followScroll, { passive: true });
    followScroll();
});

//Nothing watches the header after it is gone
onUnmounted(function () {
    resizeObserver.disconnect();
    window.removeEventListener('scroll', followScroll);
    clearTimeout(movingTimer);
});

async function logout() {
    await auth.logout();
    listings.reset();
    playlists.reset();
    songs.reset();
    artists.reset();
    albums.reset();
    genres.reset();
    settings.reset();
    modules.reset();
    logs.reset();
    users.reset();
    additions.reset();
    workers.reset();
    router.push({ name: 'login' });
}
</script>
