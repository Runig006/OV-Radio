<template>
    <AppDialog v-model="isOpen" :title="title">
        <form @submit.prevent="confirmName">
            <div class="dms-input-wrapper">
                <input
                    v-model="text"
                    type="text"
                    class="dms-input"
                    :placeholder="t('radios.nameLabel')"
                    :aria-label="t('radios.nameLabel')"
                    :disabled="isSending"
                >
            </div>
        </form>
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="isOpen = false">
                {{ t('radios.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-primary"
                :class="{ loading: isSending }"
                :disabled="isSending || text.trim() === ''"
                @click="confirmName"
            >
                {{ confirmText }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';

//The dialog that asks only the name of a radio, to make one or to rename one. It sends nothing: the parent saves the
//radio when it hears confirm, and closes the dialog
const props = defineProps({
    //The heading and the text of the button that confirms, already translated by the parent
    title: {
        type: String,
        required: true
    },
    confirmText: {
        type: String,
        required: true
    },
    //The name the field starts with
    name: {
        type: String,
        default: ''
    },
    //The parent is saving: the field and the button wait
    isSending: {
        type: Boolean,
        default: false
    }
});
//Whether it is open: v-model
const isOpen = defineModel({ type: Boolean, default: false });
const emit = defineEmits(['confirm']);

const { t } = useI18n();
const text = ref(props.name);

//The field starts again each time the dialog opens
watch(isOpen, function (isShown) {
    if (isShown) {
        text.value = props.name;
    }
});

function confirmName() {
    if (props.isSending || text.value.trim() === '') {
        return;
    }
    emit('confirm', text.value.trim());
}
</script>
