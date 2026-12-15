<template>
    <div class="group-card" :title="title">
        <div class="box">
            <div class="inside" :class="{ opens: hasPhoto }">
                <span v-if="!hasSlot" class="shelf" aria-hidden="true">
                    <span v-for="(place, index) in places" :key="index" class="place" :class="place"></span>
                </span>
                <span v-if="hasSlot || hasPhoto" class="picture" :class="{ contain: fit === 'contain' }">
                    <slot name="picture">
                        <img
                            v-if="fit === 'contain'"
                            class="backdrop"
                            :class="{ loaded: isLoaded }"
                            :src="imageUrl"
                            alt=""
                            aria-hidden="true"
                            loading="lazy"
                            decoding="async"
                        >
                        <img
                            class="image"
                            :class="{ loaded: isLoaded }"
                            :src="imageUrl"
                            alt=""
                            loading="lazy"
                            decoding="async"
                            @load="isLoaded = true"
                            @error="hasFailed = true"
                        >
                    </slot>
                </span>
            </div>
            <span class="label">
                <span class="label-title">{{ title }}</span>
                <span class="label-subtitle">{{ subtitle }}</span>
            </span>
            <span class="gloss" aria-hidden="true"></span>
        </div>
    </div>
</template>

<script setup>
import { computed, ref, useSlots, watch } from 'vue';

//Discs that fit in the case
const SHELF_PLACES = 12;
//The shells of the palette
const SHELLS = 8;

//An artist, an album, a genre or a playlist: the case of its discs, with its name on the LCD under it. Its picture is
//the front, which slides down when hovered; without one the discs show. The picture slot puts something else instead
const props = defineProps({
    title: { type: String, required: true },
    subtitle: { type: String, default: '' },
    //The public URL of the picture; null when there is none
    imageUrl: { type: String, default: null },
    //cover fills the square; contain shows the whole picture, with a blurred copy of it behind
    fit: {
        type: String,
        default: 'cover'
    },
    //How many songs it holds: one disc each, up to what fits
    discs: { type: Number, default: 0 },
    //The shell of its first disc, the others follow; the id of the group, so it always shows the same ones
    firstShell: { type: Number, default: 0 }
});

const slots = useSlots();
const isLoaded = ref(false);
const hasFailed = ref(false);

//The parent put something of its own in the place of the picture
const hasSlot = computed(function () {
    return slots.picture !== undefined;
});

//It has a picture that loads: the front of the case, over the discs
const hasPhoto = computed(function () {
    return !hasSlot.value && props.imageUrl !== null && !hasFailed.value;
});

//The classes of each place of the case: a disc with its shell, or empty
const places = computed(function () {
    const found = [];
    for (let index = 0; index < SHELF_PLACES; index++) {
        if (index < props.discs) {
            found.push('full ov-shell-' + ((props.firstShell + index) % SHELLS));
        } else {
            found.push('');
        }
    }
    return found;
});

//A new picture is tried again from scratch
watch(function () {
    return props.imageUrl;
}, function () {
    isLoaded.value = false;
    hasFailed.value = false;
});
</script>
