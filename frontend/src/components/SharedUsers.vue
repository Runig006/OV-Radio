<template>
    <AppSheet
        class="shared-users"
        :title="t('sharing.users')"
        icon="person"
        :note="t('sharing.userTotal', { total: users.length }, users.length)"
        :intro="t('sharing.usersHint')"
    >
        <ul class="user-list">
            <li v-for="(user, index) in users" :key="user.user_id" class="user">
                <span class="user-name">{{ getUserLabel(user) }}</span>
                <span v-if="isLockedEditor(user)" class="lcd-tag">{{ t('sharing.canEdit') }}</span>
                <div v-else class="user-edit">
                    <span class="user-label">{{ t('sharing.canEdit') }}</span>
                    <CheckBoxInput
                        v-model="user.can_edit"
                        :name="'users.' + index + '.can_edit'"
                        switch
                        :aria-label="t('sharing.canEdit')"
                    />
                </div>
                <button
                    v-if="user.user_id !== auth.user.id"
                    type="button"
                    class="btn btn-danger btn-icon"
                    :title="t('sharing.removeUser')"
                    :aria-label="t('sharing.removeUser')"
                    @click="removeUser(index)"
                >
                    <i class="fa-solid fa-trash" aria-hidden="true"></i>
                </button>
            </li>
        </ul>
        <div class="body">
            <FieldRow label="sharing.addUser" name="add_user" wide>
                <SelectInput
                    v-model="pickedUser"
                    name="add_user"
                    allow-empty
                    :simple-value="false"
                    value-by="id"
                    text-by="name"
                    :options="searchUsers"
                    :aria-label="t('sharing.addUser')"
                />
            </FieldRow>
        </div>
    </AppSheet>
</template>

<script setup>
import { ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from './AppSheet.vue';
import CheckBoxInput from '@doubledot/dmsc/components/form/inputs/checkBoxInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import FieldRow from './form/FieldRow.vue';
import { searchUserNames } from '../api/playlists.js';
import { useAuthStore } from '../stores/auth.js';

//Who a playlist or a radio is shared with, {user_id, user_name, can_edit}: the list is changed in place, the page that holds it
//sends it. It is the same for both, so it lives here once
const users = defineModel({ type: Array, required: true });

const props = defineProps({
    //The user that cannot be made a reader nor taken out: who makes the row. null leaves everybody free
    lockedUserId: { type: Number, default: null }
});

const { t } = useI18n();
const auth = useAuthStore();
//The user just picked in the search, before it joins the list
const pickedUser = ref(null);

//A user picked in the search joins the list, to read it until the switch says otherwise
watch(pickedUser, function (picked) {
    if (picked === null || picked === undefined) {
        return;
    }
    if (!hasUser(picked.id)) {
        users.value.push({ user_id: picked.id, user_name: picked.name, can_edit: false });
    }
    pickedUser.value = null;
});

function removeUser(index) {
    users.value.splice(index, 1);
}

function hasUser(userId) {
    for (const user of users.value) {
        if (user.user_id === userId) {
            return true;
        }
    }
    return false;
}

//The users whose name has the text, without the ones already in the list
async function searchUsers(query) {
    const found = await searchUserNames(query ?? '');
    const options = [];
    for (const row of found) {
        if (!hasUser(row.id)) {
            options.push({ id: row.id, name: row.name });
        }
    }
    return options;
}

function getUserLabel(user) {
    if (user.user_id === auth.user.id) {
        return t('sharing.you', { name: user.user_name });
    }
    return user.user_name;
}

//Who makes the row edits it, whatever the switch would say
function isLockedEditor(user) {
    return props.lockedUserId !== null && user.user_id === props.lockedUserId;
}
</script>
