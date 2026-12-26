<template>
    <div class="ghost-songs">
        <p v-if="isLoading" class="message">{{ t('groups.ghosts.loading') }}</p>
        <template v-else-if="results !== null">
            <div v-for="result in results" :key="result.module" class="ghost-module">
                <p class="ghost-module-name">{{ moduleLabel(result.module) }}</p>
                <p v-if="result.error !== undefined" class="ghost-module-error">{{ result.error }}</p>
                <p v-else-if="result.songs.length === 0" class="ghost-module-empty">{{ t('groups.ghosts.noSongs') }}</p>
                <ul v-else class="ghost-list">
                    <li v-for="(ghost, ghostIndex) in result.songs" :key="ghostIndex" class="ghost-song">
                        <input
                            :id="checkId(result.module, ghostIndex)"
                            type="checkbox"
                            class="dms-input"
                            :checked="checked.includes(ghost)"
                            :disabled="queued.includes(ghost)"
                            @change="toggleChecked(ghost, $event.target.checked)"
                        >
                        <label class="ghost-song-text" :for="checkId(result.module, ghostIndex)">
                            <span class="ghost-song-title">{{ ghost.title }}</span>
                            <span class="ghost-song-facts">{{ hintFactsText(ghost) }}</span>
                        </label>
                        <span v-if="queued.includes(ghost)" class="ghost-badge">{{ t('groups.ghosts.queued') }}</span>
                        <button v-else type="button" class="btn btn-secondary" @click="openCarousel([ghost])">
                            <i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i>
                            {{ t('groups.ghosts.findOne') }}
                        </button>
                    </li>
                </ul>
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
import FindCarouselDialog from './FindCarouselDialog.vue';
import { listGhostSongs } from '../api/ghosts.js';
import { moduleLabel } from '../i18n.js';
import { hintFactsText } from '../songDisplay.js';
import { useToastStore } from '../stores/toasts.js';
import { slugify } from '../utils.js';

//The songs of an album the library does not have, as the modules that know discographies list them: each one, the checked
//ones or all of them are searched and downloaded in the carousel. Nothing is kept: closing the page forgets them
const props = defineProps({
    //An album of the library, or null with album
    albumId: { type: Number, default: null },
    //An album the library does not have, as listGhostAlbums gave it
    album: { type: Object, default: null }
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
    return [props.albumId, props.album];
}, loadGhosts, { immediate: true });

async function loadGhosts() {
    isLoading.value = true;
    results.value = null;
    checked.value = [];
    queued.value = [];
    try {
        const answer = await listGhostSongs(props.albumId, props.album);
        results.value = answer.results;
    } catch (error) {
        toasts.showError(error);
    } finally {
        isLoading.value = false;
    }
}

function checkId(moduleName, ghostIndex) {
    return slugify('ghost-' + moduleName + '-' + ghostIndex);
}

function toggleChecked(ghost, isOn) {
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
