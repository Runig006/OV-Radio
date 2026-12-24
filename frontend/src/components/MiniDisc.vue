<template>
    <div class="mini-disc" :class="classes">
        <div class="disc">
            <span class="ov-record"></span>
        </div>
        <div v-if="image !== null && !hasFailed" class="cover">
            <img
                class="backdrop"
                :class="{ loaded: isLoaded }"
                :src="image"
                alt=""
                aria-hidden="true"
                loading="lazy"
                decoding="async"
            >
            <img
                class="image"
                :class="{ loaded: isLoaded }"
                :src="image"
                alt=""
                loading="lazy"
                decoding="async"
                @load="isLoaded = true"
                @error="hasFailed = true"
            >
        </div>
        <span class="shutter"></span>
        <span v-if="tag !== null && !compact" class="tag" :class="tag.tone">
            <span :class="{ blink: tag.blink }">{{ t(tag.text) }}</span>
        </span>
        <span v-if="expiryText !== ''" class="expiry" role="img" :aria-label="expiryText" :title="expiryText">
            <svg class="icon" viewBox="0 0 8 8" shape-rendering="crispEdges" aria-hidden="true">
                <path :d="HOURGLASS_PATH"></path>
            </svg>
        </span>
        <div class="label">
            <template v-if="!compact">
                <span class="title">{{ song.title }}</span>
                <span class="subtitle" :class="subtitleClass">{{ subtitle }}</span>
            </template>
        </div>
        <span class="gloss" aria-hidden="true"></span>
    </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { PIXEL_ICONS, toPixelPath } from '../pixelIcons.js';
import { getSongShellClass, useSongDisplay } from '../songDisplay.js';
import { SONG_STATUS } from '../songStatus.js';
import { getSongCover } from '../stores/library.js';

//Statuses whose file has its cover inside
const SAVED_STATUSES = [SONG_STATUS.READY, SONG_STATUS.PLACE_PENDING, SONG_STATUS.TAG_UNSURE];

const HOURGLASS_PATH = toPixelPath(PIXEL_ICONS.hourglass);

//The front of a MiniDisc: the disc behind the cover window, the shutter, the tag of what goes on with the song and the label with
//its title. The cards flip it, the rows and the player of a radio show it as it is
const props = defineProps({
    //A SongResource of the API
    song: { type: Object, required: true },
    //The small one of a row: no texts on the label, no tag
    compact: { type: Boolean, default: false },
    //The record turns while the song sounds
    spinning: { type: Boolean, default: false },
    //When a temporary song expires, already translated, under the hourglass on the cover; empty for one that stays
    expiryText: { type: String, default: '' }
});

const { t } = useI18n();
const { tag, subtitle, subtitleClass } = useSongDisplay(function () {
    return props.song;
});
const isLoaded = ref(false);
const hasFailed = ref(false);

//The shell of the song and the tone of its tag, which sets the motion of the disc
const classes = computed(function () {
    const list = [getSongShellClass(props.song)];
    if (tag.value !== null) {
        list.push(tag.value.tone);
    }
    if (props.compact) {
        list.push('compact');
    }
    if (props.spinning) {
        list.push('spinning');
    }
    return list;
});

//Its own picture, else its album's; without either the disc shows plain
const image = computed(function () {
    if (!SAVED_STATUSES.includes(props.song.status)) {
        return null;
    }
    return getSongCover(props.song);
});

//A new picture, a new cover after the tagger: tried again from scratch
watch(image, function () {
    isLoaded.value = false;
    hasFailed.value = false;
});
</script>
