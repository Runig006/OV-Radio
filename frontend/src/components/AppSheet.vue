<template>
    <section class="sheet">
        <div class="head">
            <svg
                v-if="icon"
                :class="[shellClass, { chip: shellClass !== '' }]"
                viewBox="0 0 8 8"
                shape-rendering="crispEdges"
                aria-hidden="true"
            >
                <path :d="iconPath" fill="currentColor"></path>
            </svg>
            <h2>{{ title }}</h2>
            <span v-if="note" class="note">{{ note }}</span>
            <div v-if="$slots.head" class="tools">
                <slot name="head"></slot>
            </div>
        </div>
        <p v-if="intro" class="intro">{{ intro }}</p>
        <slot></slot>
        <div v-if="$slots.foot" class="foot">
            <slot name="foot"></slot>
        </div>
    </section>
</template>

<script setup>
import { computed } from 'vue';
import { PIXEL_ICONS, toPixelPath } from '../pixelIcons.js';

//The box of a form or of a block of data: its title, an optional icon, note and intro, then the body and the foot. The
//head slot puts a control at the right of the head, after the note
const props = defineProps({
    //The heading, already translated by the parent
    title: { type: String, required: true },
    //A name of PIXEL_ICONS
    icon: { type: String, default: null },
    //Short text at the right of the title, already translated
    note: { type: String, default: null },
    //Text under the title, already translated
    intro: { type: String, default: null },
    //A shell class of the palette (ov-shell-3): the icon then sits on a chip of that colour, as the one of a radio does
    shellClass: { type: String, default: '' }
});

const iconPath = computed(function () {
    return toPixelPath(PIXEL_ICONS[props.icon]);
});
</script>
