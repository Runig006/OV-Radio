<template>
    <AppDialog
        :model-value="modelValue"
        :title="title"
        class="speaker-dialog"
        @update:model-value="emit('update:modelValue', $event)"
    >
        <div class="targets">
            <button
                v-for="radio in targetRadios"
                :key="radio.id"
                type="button"
                class="spine target"
                :class="getRadioShellClass(radio)"
                :disabled="isBusy"
                @click="emit('pick', radio)"
            >
                <span class="label">
                    <span class="title">{{ radio.name }}</span>
                    <span class="sub">{{ getCountText(radio) }}</span>
                </span>
            </button>
            <button
                v-if="speaker !== null && speaker.radio_id !== null"
                type="button"
                class="spine target ov-shell-failed"
                :disabled="isBusy"
                @click="emit('pick', null)"
            >
                <span class="label">
                    <span class="title">{{ t('radios.devices.leaveFree') }}</span>
                    <span class="sub">{{ t('radios.devices.leaveFreeHint') }}</span>
                </span>
            </button>
        </div>
        <ListingScroll :listing-key="RADIOS_KEY" is-inline />
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="emit('update:modelValue', false)">
                {{ t('radios.cancel') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';
import ListingScroll from './ListingScroll.vue';
import { useListing } from '../composables/useListing.js';
import { getRadioShellClass, getSpeakerName } from '../songDisplay.js';

//The radios a speaker can move to
const RADIOS_KEY = 'speaker-move-radios';

//Where a speaker goes: the other radios, and last none of them. The parent saves what is picked and closes it
const props = defineProps({
    //Whether it is open: v-model
    modelValue: {
        type: Boolean,
        default: false
    },
    //The speaker that moves; null before the first one
    speaker: {
        type: Object,
        default: null
    },
    //The saved speakers, to count the ones of each radio
    speakers: {
        type: Array,
        required: true
    },
    isBusy: {
        type: Boolean,
        default: false
    }
});
//pick carries the radio, or null for none
const emit = defineEmits(['update:modelValue', 'pick']);

const { t } = useI18n();
const { rows: radios } = useListing(RADIOS_KEY, 'radios', {}, function () {
    return props.modelValue;
});

const title = computed(function () {
    if (props.speaker === null) {
        return '';
    }
    return t('radios.devices.moveTitle', { name: getSpeakerName(props.speaker) });
});

const targetRadios = computed(function () {
    const targets = [];
    for (const radio of radios.value) {
        if (props.speaker !== null && radio.id !== props.speaker.radio_id) {
            targets.push(radio);
        }
    }
    return targets;
});

function getCountText(radio) {
    let count = 0;
    for (const speaker of props.speakers) {
        if (speaker.radio_id === radio.id) {
            count += 1;
        }
    }
    return t('radios.devices.count', { count: count }, count);
}
</script>
