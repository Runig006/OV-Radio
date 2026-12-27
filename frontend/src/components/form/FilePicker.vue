<template>
    <label
        class="file-picker"
        :class="[compact ? 'compact btn btn-secondary' : 'tray', { over: isOver }]"
        @dragover.prevent="isOver = true"
        @dragleave="isOver = false"
        @drop.prevent="dropFiles"
    >
        <input
            :id="inputId"
            class="native"
            type="file"
            :name="name"
            :accept="accept"
            :multiple="multiple"
            :aria-label="t(label)"
            @change="pickFiles"
        />
        <template v-if="!compact">
            <span class="window" aria-hidden="true">
                <span class="disc">
                    <span class="ov-record"></span>
                    <span class="shutter"></span>
                    <span class="paper"></span>
                </span>
            </span>
            <span class="mouth" aria-hidden="true"></span>
        </template>
        <slot></slot>
    </label>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { slugify } from '../../utils.js';

//The only place of the app that takes files from the computer, picked or dropped: a tray with the player drawn in it,
//or a button when it is compact. The slot is its text. It sends nothing: whoever uses it decides what to do with the
//files
const props = defineProps({
    name: { type: String, required: true },
    //The i18n key of the label
    label: { type: String, required: true },
    //What it takes, as the accept of an input: 'image/*,.zip'
    accept: { type: String, required: true },
    multiple: { type: Boolean, default: false },
    compact: { type: Boolean, default: false }
});
//pick: the files it takes, a list with one at least. refuse: the names of the ones it does not, empty when it took them
//all
const emit = defineEmits(['pick', 'refuse']);

const { t } = useI18n();
const isOver = ref(false);

//The id the label of the row points at
const inputId = computed(function () {
    return slugify(props.name);
});

function pickFiles(event) {
    const input = event.target;
    //A copy: emptying the input empties its list too
    const files = Array.from(input.files);
    //Emptied, so the same file can be picked again
    input.value = '';
    takeFiles(files);
}

function dropFiles(event) {
    isOver.value = false;
    const files = Array.from(event.dataTransfer.files);
    if (props.multiple) {
        takeFiles(files);
    } else {
        takeFiles(files.slice(0, 1));
    }
}

//The accept of the input only filters its window: a dropped file, or one picked with "all files", comes as it is
function takeFiles(files) {
    if (files.length === 0) {
        return;
    }
    const taken = [];
    const refusedNames = [];
    for (const file of files) {
        if (isAccepted(file)) {
            taken.push(file);
        } else {
            refusedNames.push(file.name);
        }
    }
    emit('refuse', refusedNames);
    if (taken.length > 0) {
        emit('pick', taken);
    }
}

//By its extension, by its type or by the group of its type, as the browser reads the accept
function isAccepted(file) {
    const name = file.name.toLowerCase();
    for (const part of props.accept.split(',')) {
        const wanted = part.trim();
        if (wanted.startsWith('.')) {
            if (name.endsWith(wanted)) {
                return true;
            }
        } else if (wanted.endsWith('/*')) {
            if (file.type.startsWith(wanted.slice(0, -1))) {
                return true;
            }
        } else if (file.type === wanted) {
            return true;
        }
    }
    return false;
}
</script>
