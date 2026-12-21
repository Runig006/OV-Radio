<template>
    <div class="picture-input">
        <span class="preview" :class="{ contain: fit === 'contain' }">
            <img v-if="shownUrl !== null && !hasFailed" :src="shownUrl" alt="" @error="hasFailed = true">
            <span v-else class="lcd-tag dim">{{ t('app.picture.none') }}</span>
        </span>
        <div class="buttons">
            <label class="btn btn-secondary pick">
                <input
                    :id="inputId"
                    class="file"
                    type="file"
                    accept="image/*"
                    :name="name"
                    :aria-label="t(label)"
                    @change="pickFile"
                />
                <i class="fa-solid fa-image" aria-hidden="true"></i>
                {{ ownUrl === null ? t('app.picture.pick') : t('app.picture.change') }}
            </label>
            <button v-if="ownUrl !== null" type="button" class="btn btn-danger" @click="removePicture">
                <i class="fa-solid fa-trash" aria-hidden="true"></i> {{ t('app.picture.remove') }}
            </button>
            <button v-if="modelValue !== null" type="button" class="btn btn-secondary" @click="undo">
                <i class="fa-solid fa-rotate-left" aria-hidden="true"></i> {{ t('app.picture.undo') }}
            </button>
        </div>
    </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { slugify } from '../../utils.js';

//The picture of a row in a form, as it will be once saved. The value is the change: null leaves the picture of the row,
//{file: File} puts that one and {file: null} takes it out; api/images.js applies it after the row is saved
const props = defineProps({
    modelValue: { type: Object, default: null },
    name: { type: String, required: true },
    //The i18n key of the label of the row
    label: { type: String, required: true },
    //The URL of the picture the row has; null when it has none
    imageUrl: { type: String, default: null },
    //The picture the row shows while it has none of its own, as the album's for a song; null when there is none
    fallbackUrl: { type: String, default: null },
    //cover fills the square; contain shows the whole picture
    fit: { type: String, default: 'cover' }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
//The picked file, shown from the browser before it is sent
const pickedUrl = ref(null);
const hasFailed = ref(false);

//The id the label of the row points at
const inputId = computed(function () {
    return slugify(props.name);
});

//The picture of its own once saved: the one it has, the one picked, or none when it is taken out
const ownUrl = computed(function () {
    if (props.modelValue === null) {
        return props.imageUrl;
    }
    return pickedUrl.value;
});

//Without a picture of its own the row shows the one it falls back on
const shownUrl = computed(function () {
    return ownUrl.value ?? props.fallbackUrl;
});

//A new file gets its own URL in the browser, the one before is let go
watch(function () {
    return props.modelValue;
}, function (change) {
    releasePicked();
    if (change !== null && change.file !== null) {
        pickedUrl.value = URL.createObjectURL(change.file);
    }
}, { immediate: true });

//A new picture is tried again from scratch
watch(shownUrl, function () {
    hasFailed.value = false;
});

onBeforeUnmount(releasePicked);

function pickFile(event) {
    const input = event.target;
    const file = input.files.length > 0 ? input.files[0] : null;
    //Emptied, so the same file can be picked again
    input.value = '';
    if (file !== null) {
        emit('update:modelValue', { file: file });
    }
}

function removePicture() {
    //A picked file that was never saved is simply dropped
    if (props.modelValue !== null && props.imageUrl === null) {
        emit('update:modelValue', null);
        return;
    }
    emit('update:modelValue', { file: null });
}

function undo() {
    emit('update:modelValue', null);
}

function releasePicked() {
    if (pickedUrl.value !== null) {
        URL.revokeObjectURL(pickedUrl.value);
        pickedUrl.value = null;
    }
}
</script>
