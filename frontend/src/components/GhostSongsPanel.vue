<template>
    <div class="ghost-songs">
        <AppLoading v-if="isLoading" />
        <template v-else-if="results !== null">
            <div v-for="result in results" :key="result.module" class="ghost-module">
                <p class="ghost-module-name">{{ moduleLabel(result.module) }}</p>
                <p v-if="result.error !== undefined" class="ghost-module-error">{{ result.error }}</p>
                <p v-else-if="result.songs.length === 0" class="ghost-module-empty">{{ t('groups.ghosts.noSongs') }}</p>
                <div v-else class="card-grid">
                    <article
                        v-for="(ghost, ghostIndex) in result.songs"
                        :key="ghostIndex"
                        class="song-card ghost-song-card"
                        :class="cardClasses(ghost)"
                        :tabindex="queued.includes(ghost) ? -1 : 0"
                        :aria-label="ghost.title"
                        :aria-disabled="queued.includes(ghost) ? 'true' : 'false'"
                        :title="hintFactsText(ghost)"
                        @click="openGhost(ghost)"
                        @keydown.enter="openGhost(ghost)"
                    >
                        <button
                            v-if="!queued.includes(ghost)"
                            type="button"
                            class="select"
                            :class="{ checked: checked.includes(ghost) }"
                            role="checkbox"
                            :aria-checked="checked.includes(ghost) ? 'true' : 'false'"
                            :aria-label="t('app.selection.pick')"
                            :title="t('app.selection.pick')"
                            @click.stop="toggleChecked(ghost)"
                            @keydown.enter.stop.prevent="toggleChecked(ghost)"
                        >
                            <span class="tick" aria-hidden="true"></span>
                        </button>
                        <GhostMiniDisc :ghost="ghost" :shell="ghostIndex" :is-queued="queued.includes(ghost)" />
                    </article>
                </div>
            </div>
            <div v-if="pendingGhosts.length > 0" class="ghost-actions">
                <button v-if="checked.length > 0" type="button" class="btn btn-primary" @click="openCarousel(checked)">
                    {{ t('groups.ghosts.findChecked', { count: checked.length }, checked.length) }}
                </button>
                <button type="button" class="btn btn-secondary" @click="openCarousel(pendingGhosts)">
                    {{ t('groups.ghosts.findAll', { count: pendingGhosts.length }, pendingGhosts.length) }}
                </button>
            </div>
        </template>
        <FindCarouselDialog v-model="isCarouselOpen" :ghosts="carouselGhosts" @queued="markQueued" />
    </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppLoading from './AppLoading.vue';
import FindCarouselDialog from './FindCarouselDialog.vue';
import GhostMiniDisc from './GhostMiniDisc.vue';
import { listGhostSongs } from '../api/ghosts.js';
import { moduleLabel } from '../i18n.js';
import { hintFactsText } from '../songDisplay.js';
import { useToastStore } from '../stores/toasts.js';

//The songs of an album the library does not have, as the modules that know discographies list them, as cards of songs
//drawn faded: a click searches and downloads one in the carousel, and the checked ones or all of them go together.
//Nothing is kept: closing the page forgets them
const props = defineProps({
    albumId: {
        type: Number,
        required: true
    }
});

const { t } = useI18n();
const toasts = useToastStore();
//One answer per module as listGhostSongs gives them; null before the first one
const results = ref(null);
const isLoading = ref(false);
//The ghosts checked, and the ones already sent to the queue from here
const checked = ref([]);
const queued = ref([]);
const isCarouselOpen = ref(false);
const carouselGhosts = ref([]);

//Every ghost of every module not sent yet
const pendingGhosts = computed(function () {
    const ghosts = [];
    for (const result of results.value ?? []) {
        for (const ghost of result.songs ?? []) {
            if (!queued.value.includes(ghost)) {
                ghosts.push(ghost);
            }
        }
    }
    return ghosts;
});

watch(function () {
    return props.albumId;
}, loadGhosts, { immediate: true });

async function loadGhosts() {
    isLoading.value = true;
    results.value = null;
    checked.value = [];
    queued.value = [];
    try {
        const answer = await listGhostSongs(props.albumId);
        results.value = answer.results;
    } catch (error) {
        toasts.showError(error);
    } finally {
        isLoading.value = false;
    }
}

//As the cards of the library: while any is checked, every card shows its checkbox
function cardClasses(ghost) {
    const isQueued = queued.value.includes(ghost);
    return {
        picking: checked.value.length > 0 && !isQueued,
        selected: checked.value.includes(ghost),
        queued: isQueued
    };
}

function openGhost(ghost) {
    if (queued.value.includes(ghost)) {
        return;
    }
    openCarousel([ghost]);
}

function toggleChecked(ghost) {
    const isOn = !checked.value.includes(ghost);
    const kept = [];
    for (const item of checked.value) {
        if (item !== ghost) {
            kept.push(item);
        }
    }
    if (isOn) {
        kept.push(ghost);
    }
    checked.value = kept;
}

function openCarousel(ghosts) {
    carouselGhosts.value = [...ghosts];
    isCarouselOpen.value = true;
}

function markQueued(ghosts) {
    const kept = [];
    for (const item of checked.value) {
        if (!ghosts.includes(item)) {
            kept.push(item);
        }
    }
    checked.value = kept;
    queued.value = [...queued.value, ...ghosts];
}
</script>
