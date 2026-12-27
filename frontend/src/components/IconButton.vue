<template>
    <component :is="tag" v-bind="tagAttributes" class="btn" :class="classes" :title="label" :aria-label="label">
        <span v-if="isRunning" class="ov-ring" aria-hidden="true"></span>
        <i v-else class="fa-solid" :class="'fa-' + icon" aria-hidden="true"></i>
        <span v-if="!isIconOnly" class="label">{{ label }}</span>
    </component>
</template>

<script setup>
import { computed } from 'vue';
import { RouterLink } from 'vue-router';

//A key with an icon and its text: a button, a link of the app with to or a plain link with href. The text is its name
//for the screen readers and its tooltip too, also when only the icon shows
const props = defineProps({
    //The Font Awesome icon, without fa-
    icon: {
        type: String,
        required: true
    },
    //Already translated
    label: {
        type: String,
        required: true
    },
    //primary, secondary or danger
    variant: {
        type: String,
        default: 'secondary'
    },
    //A route: the key is a link of the app
    to: {
        type: [Object, String],
        default: null
    },
    //An address: the key is a plain link, a download for one
    href: {
        type: String,
        default: null
    },
    //A square key, the text only in the tooltip
    isIconOnly: {
        type: Boolean,
        default: false
    },
    //What it does runs: the key waits and does not take another click
    isBusy: {
        type: Boolean,
        default: false
    },
    //Something it started goes on: a ring instead of the icon, and the key still works
    isRunning: {
        type: Boolean,
        default: false
    },
    disabled: {
        type: Boolean,
        default: false
    }
});

const tag = computed(function () {
    if (props.to !== null) {
        return RouterLink;
    }
    if (props.href !== null) {
        return 'a';
    }
    return 'button';
});

const tagAttributes = computed(function () {
    if (props.to !== null) {
        return { to: props.to };
    }
    if (props.href !== null) {
        return { href: props.href };
    }
    return {
        type: 'button',
        disabled: props.disabled || props.isBusy
    };
});

const classes = computed(function () {
    return [
        'btn-' + props.variant,
        {
            'btn-icon': props.isIconOnly,
            loading: props.isBusy
        }
    ];
});
</script>
