<template>
    <!-- Holds the place of the expanded header in the flow, so the page does not move when the header turns compact -->
    <div class="app-header-space" :style="{ height: spacerHeight + 'px' }"></div>
    <!-- The header is fixed at the top; compact once the page has scrolled at all -->
    <header ref="headerEl" class="app-header" :class="{ compact: isCompact }">
        <div class="lcd">
            <div class="top">
                <img class="logo" src="../assets/brand/ov-radio-lcd.svg" :alt="t('app.title')">

                <div class="account">
                    <RouterLink :to="{ name: 'profile' }" class="user" :title="t('app.profile.title')">
                        <i class="fa-solid fa-user"></i> {{ auth.user.name }}
                        <i
                            v-if="accounts.hasExpired"
                            class="fa-solid fa-triangle-exclamation account-warning"
                            :title="t('accounts.expiredMark')"
                        ></i>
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
import { useAccountsStore } from '../stores/accounts.js';
import { useAuthStore } from '../stores/auth.js';
import { resetLibrary } from '../stores/library.js';
import { useLibraryViewStore } from '../stores/libraryView.js';
import { useExternalKeysStore } from '../stores/externalKeys.js';
import { useLogsStore } from '../stores/logs.js';
import { useModulesStore } from '../stores/modules.js';

//The sections of the LCD in the order of the screen: the route each one opens, and the section its pages carry in meta
const SECTIONS = [
    { key: 'radios', route: 'radios', label: 'app.nav.radios', icon: 'radio' },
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
const accounts = useAccountsStore();
const libraryView = useLibraryViewStore();
const modules = useModulesStore();
const logs = useLogsStore();
const externalKeys = useExternalKeysStore();

//Each section with the pixel path of its icon
const sections = SECTIONS.map(function (section) {
    return { ...section, path: toPixelPath(PIXEL_ICONS[section.icon]) };
});

//Which section the screen is on: the section in the meta of its route, so the subviews and the settings pages count; -1
//on none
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
    //An account of the user whose session is dead is told in the profile entry
    accounts.start();
    measureHeader();
    resizeObserver = new ResizeObserver(measureHeader);
    resizeObserver.observe(headerEl.value);
    window.addEventListener('scroll', followScroll, { passive: true });
    followScroll();
});

//Nothing watches the header after it is gone
onUnmounted(function () {
    accounts.stop();
    resizeObserver.disconnect();
    window.removeEventListener('scroll', followScroll);
    clearTimeout(movingTimer);
});

async function logout() {
    await auth.logout();
    resetLibrary();
    libraryView.reset();
    modules.reset();
    logs.reset();
    externalKeys.reset();
    accounts.reset();
    router.push({ name: 'login' });
}
</script>
