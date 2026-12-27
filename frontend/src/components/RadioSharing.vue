<template>
    <div class="sharing">
        <Form class="sharing-users" @submit="saveUsers">
            <SharedUsers v-model="users" :locked-user-id="null" />
            <SaveBar
                :text="isUsersChanged ? t('app.form.changed') : t('app.form.unchanged')"
                :is-lit="isUsersChanged"
                :is-saving="isSavingUsers"
                :save-text="t('radios.shareSave')"
            />
        </Form>
        <RadioModeSheet class="sharing-mode" :radio="radio" />
    </div>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { Form } from 'vee-validate';
import RadioModeSheet from './RadioModeSheet.vue';
import SaveBar from './SaveBar.vue';
import SharedUsers from './SharedUsers.vue';
import { useBusyRequest } from '../composables/useBusyRequest.js';
import { useRadiosStore } from '../stores/library.js';
import { useToastStore } from '../stores/toasts.js';

//The sharing of a radio, the panel its editors open: who it is shared with and its mode. The users are a copy, as
//{user_id, user_name, can_edit}, that the form changes until it is saved; it starts with the ones the radio has
const props = defineProps({
    //A radio of stores/library.js
    radio: {
        type: Object,
        required: true
    }
});

const { t } = useI18n();
const radios = useRadiosStore();
const toasts = useToastStore();
const users = ref([]);
const loadedUsers = ref('');
const { isBusy: isSavingUsers, run: runSave } = useBusyRequest();

//The copy differs from the users the radio has
const isUsersChanged = computed(function () {
    return JSON.stringify(buildUsers()) !== loadedUsers.value;
});

fillUsers();

function fillUsers() {
    users.value = [];
    for (const user of props.radio.users) {
        users.value.push({
            user_id: user.user_id,
            user_name: user.user_name,
            can_edit: user.can_edit
        });
    }
    loadedUsers.value = JSON.stringify(buildUsers());
}

//The users in the shape of POST /radios/save
function buildUsers() {
    const built = [];
    for (const user of users.value) {
        built.push({ user_id: user.user_id, can_edit: user.can_edit });
    }
    return built;
}

async function saveUsers() {
    const isDone = await runSave(function () {
        return radios.save([{ id: props.radio.id, users: buildUsers() }]);
    });
    if (isDone) {
        toasts.showSuccess(t('radios.shareSaved'));
        fillUsers();
    }
}
</script>
