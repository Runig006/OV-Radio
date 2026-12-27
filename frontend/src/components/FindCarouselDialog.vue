<template>
    <AppDialog
        class="find-carousel"
        :model-value="modelValue"
        :title="t('groups.ghosts.carouselTitle')"
        @update:model-value="setOpen"
    >
        <template v-if="slide !== null">
            <div class="carousel-head">
                <button
                    type="button"
                    class="btn btn-secondary"
                    :disabled="index === 0"
                    :aria-label="t('groups.ghosts.previous')"
                    :title="t('groups.ghosts.previous')"
                    @click="go(index - 1)"
                >
                    <i class="fa-solid fa-chevron-left" aria-hidden="true"></i>
                </button>
                <div class="carousel-wanted">
                    <span class="carousel-count">
                        {{ t('groups.ghosts.position', { position: index + 1, total: slides.length }) }}
                    </span>
                    <span class="carousel-title">{{ slide.ghost.title }}</span>
                    <span class="carousel-facts">{{ hintFactsText(slide.ghost) }}</span>
                </div>
                <button
                    type="button"
                    class="btn btn-secondary"
                    :disabled="index === slides.length - 1"
                    :aria-label="t('groups.ghosts.next')"
                    :title="t('groups.ghosts.next')"
                    @click="go(index + 1)"
                >
                    <i class="fa-solid fa-chevron-right" aria-hidden="true"></i>
                </button>
            </div>

            <!-- One dot per song: lit when one of its found songs is chosen, dim while it is still searched -->
            <div v-if="slides.length > 1" class="carousel-dots">
                <button
                    v-for="(item, itemIndex) in slides"
                    :key="itemIndex"
                    type="button"
                    class="carousel-dot"
                    :class="dotClass(item, itemIndex)"
                    :aria-label="item.ghost.title"
                    :title="item.ghost.title"
                    @click="go(itemIndex)"
                ></button>
            </div>

            <AppLoading
                v-if="slide.state === WAITING || slide.state === SEARCHING"
                :text="t('groups.ghosts.searching')"
            />
            <p v-else-if="slide.state === FAILED" class="found-module-error">{{ slide.error }}</p>
            <template v-else>
                <div v-if="slide.library.length > 0" class="found-module">
                    <p class="found-module-name">{{ t('radio.add.findLibrary') }}</p>
                    <ul class="found-songs">
                        <li v-for="song in slide.library" :key="song.id" class="found-song">
                            <span class="found-song-text">
                                <span class="found-song-title">{{ song.title }}</span>
                                <span class="found-song-facts">{{ hintFactsText(song) }}</span>
                            </span>
                            <span class="found-badge">{{ t('radio.add.findInLibrary') }}</span>
                        </li>
                    </ul>
                </div>
                <!-- One block per module; a found song the library has cannot be chosen, one in the trash is brought back -->
                <div v-for="result in slide.results" :key="result.module" class="found-module">
                    <p class="found-module-name">{{ moduleLabel(result.module) }}</p>
                    <p v-if="result.error !== undefined" class="found-module-error">{{ result.error }}</p>
                    <p v-else-if="result.songs.length === 0" class="found-module-empty">{{ t('radio.add.findNoSongs') }}</p>
                    <ul v-else class="found-songs">
                        <li v-for="(song, songIndex) in result.songs" :key="songIndex">
                            <button
                                type="button"
                                class="found-song found-choice"
                                :class="{ chosen: isChosen(slide, result.module, songIndex) }"
                                :aria-pressed="isChosen(slide, result.module, songIndex)"
                                :disabled="isSending || isHad(song)"
                                @click="choose(result.module, songIndex, song)"
                            >
                                <span class="found-song-text">
                                    <span class="found-song-title">{{ song.title }}</span>
                                    <span class="found-song-facts">{{ hintFactsText(song) }}</span>
                                </span>
                                <span v-if="song.deleted" class="found-badge">{{ t('radio.add.findInTrash') }}</span>
                                <span v-else-if="song.song_id !== null" class="found-badge">
                                    {{ t('radio.add.findInLibrary') }}
                                </span>
                                <i
                                    v-if="isChosen(slide, result.module, songIndex)"
                                    class="fa-solid fa-check"
                                    aria-hidden="true"
                                ></i>
                            </button>
                        </li>
                    </ul>
                </div>
            </template>
        </template>

        <template #actions>
            <span class="carousel-chosen">{{ t('groups.ghosts.chosen', { count: chosenCount }, chosenCount) }}</span>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ t('groups.ghosts.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-primary"
                :class="{ loading: isSending }"
                :disabled="isSending || chosenCount === 0"
                @click="sendChoices"
            >
                <i class="fa-solid fa-cloud-arrow-down" aria-hidden="true"></i> {{ t('groups.ghosts.download') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';
import { ApiError } from '../api/client.js';
import { addDownload } from '../api/downloads.js';
import { findGhostSong, restoreSongs } from '../api/songs.js';
import { getApiErrorText } from '../errorTexts.js';
import { moduleLabel } from '../i18n.js';
import { hintFactsText } from '../songDisplay.js';
import { useToastStore } from '../stores/toasts.js';
import AppLoading from './AppLoading.vue';

//The search of several ghost songs, one page each: every song is searched in turn, never at once, and its page fills
//when its answer comes. The user chooses one found song on each page, or none, and the chosen ones are downloaded together
//at the end, each named as its ghost; one in the trash is brought back instead
const props = defineProps({
    //Whether it is open: v-model
    modelValue: {
        type: Boolean,
        default: false
    },
    //The ghost songs, hints as listGhostSongs gave them
    ghosts: {
        type: Array,
        default: function () {
            return [];
        }
    }
});
//queued: the ghosts whose chosen song went to the queue or came back from the trash
const emit = defineEmits(['update:modelValue', 'queued']);

//The states of a page: not searched yet, searched now, with its answer, or the search failed
const WAITING = 'waiting';
const SEARCHING = 'searching';
const DONE = 'done';
const FAILED = 'failed';

const { t } = useI18n();
const toasts = useToastStore();
//One page per ghost: {ghost, state, library, results, error, choice}; choice is {module, index, song} or null
const slides = ref([]);
const index = ref(0);
const isSending = ref(false);
//Each opening searches on its own: a search of an older one stops when it sees a newer number
let searchRun = 0;

const slide = computed(function () {
    return slides.value[index.value] ?? null;
});

const chosenCount = computed(function () {
    let count = 0;
    for (const item of slides.value) {
        if (item.choice !== null) {
            count += 1;
        }
    }
    return count;
});

watch(function () {
    return props.modelValue;
}, function (isOpen) {
    searchRun += 1;
    if (isOpen) {
        openSlides();
    }
});

function setOpen(value) {
    emit('update:modelValue', value);
}

function openSlides() {
    const built = [];
    for (const ghost of props.ghosts) {
        built.push({
            ghost: ghost,
            state: WAITING,
            library: [],
            results: [],
            error: null,
            choice: null
        });
    }
    slides.value = built;
    index.value = 0;
    searchSlides(searchRun);
}

//The pages in their order, one after another
async function searchSlides(run) {
    for (const item of slides.value) {
        if (run !== searchRun) {
            return;
        }
        item.state = SEARCHING;
        try {
            const answer = await findGhostSong(item.ghost);
            item.library = answer.library;
            item.results = answer.results;
            item.state = DONE;
        } catch (error) {
            item.error = describeError(error);
            item.state = FAILED;
        }
    }
}

function describeError(error) {
    if (error instanceof ApiError) {
        return getApiErrorText(error);
    }
    return error.message;
}

function go(target) {
    if (target >= 0 && target < slides.value.length) {
        index.value = target;
    }
}

function dotClass(item, itemIndex) {
    return {
        current: itemIndex === index.value,
        chosen: item.choice !== null,
        pending: item.state === WAITING || item.state === SEARCHING,
        failed: item.state === FAILED
    };
}

//A found song the library has, out of the trash: there is nothing to download
function isHad(song) {
    return song.song_id !== null && !song.deleted;
}

function isChosen(item, moduleName, songIndex) {
    return item.choice !== null && item.choice.module === moduleName && item.choice.index === songIndex;
}

//Choosing the chosen one again leaves the page without one; choosing another goes on to the next page
function choose(moduleName, songIndex, song) {
    const item = slide.value;
    if (isChosen(item, moduleName, songIndex)) {
        item.choice = null;
        return;
    }
    item.choice = { module: moduleName, index: songIndex, song: song };
    go(index.value + 1);
}

//The chosen songs in the order of the pages; a toast says how many went, how many were already waiting and which failed
async function sendChoices() {
    isSending.value = true;
    const sentGhosts = [];
    let queuedCount = 0;
    let waitingCount = 0;
    let restoredCount = 0;
    try {
        for (const item of slides.value) {
            if (item.choice === null) {
                continue;
            }
            const song = item.choice.song;
            try {
                if (song.deleted) {
                    const restored = await restoreSongs([song.song_id]);
                    if (!restored.restored.includes(song.song_id)) {
                        toasts.showError(new Error(t('radio.add.findNotRestored', { title: song.title })));
                        continue;
                    }
                    restoredCount += 1;
                } else {
                    const answer = await addDownload({ type: song.source.type, ref: song.source.ref, hint: song.hint });
                    if (answer.queued) {
                        queuedCount += 1;
                    } else {
                        waitingCount += 1;
                    }
                }
                sentGhosts.push(item.ghost);
            } catch (error) {
                toasts.showError(error);
            }
        }
    } finally {
        isSending.value = false;
    }
    if (sentGhosts.length === 0) {
        return;
    }
    const parts = [];
    if (queuedCount > 0) {
        parts.push(t('groups.ghosts.sentQueued', { count: queuedCount }, queuedCount));
    }
    if (waitingCount > 0) {
        parts.push(t('groups.ghosts.sentWaiting', { count: waitingCount }, waitingCount));
    }
    if (restoredCount > 0) {
        parts.push(t('groups.ghosts.sentRestored', { count: restoredCount }, restoredCount));
    }
    toasts.showSuccess(parts.join(' · '));
    emit('queued', sentGhosts);
    setOpen(false);
}
</script>
