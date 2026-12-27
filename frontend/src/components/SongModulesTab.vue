<template>
    <div class="tab-modules">
        <StateMessage
            v-if="song.info_status === INFO_STATUS.PENDING"
            :text="t('app.songWindow.modulesWaiting')"
            is-inline
        />
        <StateMessage v-else-if="notes.length === 0" :text="t('app.songWindow.noModuleComments')" is-inline />
        <section v-for="note in notes" :key="note.name" class="module-note">
            <h3 class="module-name">{{ note.label }}</h3>
            <p class="module-comment">{{ note.comment }}</p>
            <router-link
                :to="{ name: 'logs', query: { file: note.name + LOG_SUFFIX } }"
                class="module-log"
                @click="emit('leave')"
            >
                <i class="fa-solid fa-file-lines" aria-hidden="true"></i>
                {{ t('app.songWindow.tagHint.log', { module: note.label }) }}
            </router-link>
        </section>
        <IconButton
            v-if="canClean && song.module_comments !== null"
            icon="broom"
            :label="t('app.songWindow.cleanComments')"
            :is-busy="isCleaning"
            @click="clean"
        />
    </div>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import IconButton from './IconButton.vue';
import StateMessage from './StateMessage.vue';
import { useBusyRequest } from '../composables/useBusyRequest.js';
import { moduleLabel } from '../i18n.js';
import { INFO_STATUS } from '../infoStatus.js';
import { useSongsStore } from '../stores/library.js';

//The log of a module is the file of its name
const LOG_SUFFIX = '.log';

//The modules tab of the song window: what each module said of the song, and the key that cleans it when one said it
//wrong. leave is the log of a module opened, the window goes
const props = defineProps({
    song: {
        type: Object,
        required: true
    },
    //Whether the user cleans the comments
    canClean: {
        type: Boolean,
        default: false
    }
});
const emit = defineEmits(['leave']);

const { t } = useI18n();
const songs = useSongsStore();
const { isBusy: isCleaning, run: runCleaning } = useBusyRequest();

//Under the name the texts give each module
const notes = computed(function () {
    const list = [];
    const comments = props.song.module_comments ?? {};
    for (const name of Object.keys(comments)) {
        list.push({
            name: name,
            label: moduleLabel(name),
            comment: comments[name]
        });
    }
    return list;
});

//The comments of every module go
function clean() {
    runCleaning(function () {
        return songs.save([{ id: props.song.id, module_comments: null }]);
    });
}
</script>
