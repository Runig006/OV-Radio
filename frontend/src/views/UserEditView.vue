<template>
    <section class="user-edit-view">
        <Form v-if="isReady" ref="form" class="form" @submit="submit">
            <AppSheet
                :title="id === null ? t('app.users.new') : t('app.users.edit')"
                icon="person"
            >
                <FieldRow label="app.users.name" name="name" wide>
                    <GeneralInput
                        v-model="name"
                        name="name"
                        :aria-label="t('app.users.name')"
                        :custom-validation-texts="{ fieldLabel: 'app.users.name' }"
                        rules="required|max:255"
                    />
                </FieldRow>
                <FieldRow
                    label="app.users.password"
                    :hint="id === null ? null : 'app.users.passwordHint'"
                    name="password"
                    wide
                >
                    <PasswordInput
                        v-model="password"
                        name="password"
                        :aria-label="t('app.users.password')"
                        :custom-validation-texts="{ fieldLabel: 'app.users.password' }"
                        :rules="passwordRules"
                    />
                </FieldRow>
            </AppSheet>

            <AppSheet :title="t('app.users.permissions')" icon="sliders">
                <FieldRow
                    v-for="permission in PERMISSIONS"
                    :key="permission"
                    :label="'app.permissions.' + permission"
                    :hint="canSwitch(permission) ? null : 'app.users.cannotGive'"
                    :name="'permission.' + permission"
                >
                    <CheckBoxInput
                        :model-value="permissions.includes(permission)"
                        :name="'permission.' + permission"
                        :aria-label="t('app.permissions.' + permission)"
                        :custom-validation-texts="{ fieldLabel: 'app.permissions.' + permission }"
                        :disabled="!canSwitch(permission)"
                        switch
                        @update:model-value="setPermission(permission, $event)"
                    />
                </FieldRow>
            </AppSheet>

            <SaveBar
                :text="barText"
                :is-lit="id === null || isChanged"
                :is-saving="isSubmitting"
                :save-text="t('app.users.save')"
                :cancel-text="t('app.users.cancel')"
                @cancel="goToUsers"
            />
        </Form>
    </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import { Form } from 'vee-validate';
import AppSheet from '../components/AppSheet.vue';
import SaveBar from '../components/SaveBar.vue';
import CheckBoxInput from '@doubledot/dmsc/components/form/inputs/checkBoxInput.vue';
import FieldRow from '../components/form/FieldRow.vue';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import PasswordInput from '@doubledot/dmsc/components/form/inputs/passwordInput.vue';
import { useAuthStore } from '../stores/auth.js';
import { useUsersStore } from '../stores/library.js';
import { useToastStore } from '../stores/toasts.js';

//Every Permission value, in the order the rows show them
const PERMISSIONS = [
    'library.view',
    'library.edit',
    'library.add',
    'playlists.create',
    'users.manage',
    'settings.manage'
];

const props = defineProps({
    //null creates a user
    id: { type: Number, default: null }
});

const { t } = useI18n();
const router = useRouter();
const users = useUsersStore();
const auth = useAuthStore();
const toasts = useToastStore();
const form = ref(null);
const name = ref('');
const password = ref('');
//The permission values picked in the switches
const permissions = ref([]);
//The ones the user had when the form was loaded; a new user has none
const loadedPermissions = ref([]);
//What the form held when it was loaded, as getFormText() writes it
const loadedText = ref('');
const isReady = ref(false);
const isSubmitting = ref(false);

//A new user needs a password; when editing, an empty box keeps the current one
const passwordRules = computed(function () {
    return props.id === null ? 'required|min:6|max:255' : 'min:6|max:255';
});

//Whether name, password or permissions differ from what was loaded
const isChanged = computed(function () {
    return getFormText() !== loadedText.value;
});

//What the bar says: a new user is not saved yet, a user being edited says whether it changed
const barText = computed(function () {
    if (props.id === null) {
        return t('app.form.new');
    }
    return isChanged.value ? t('app.form.changed') : t('app.form.unchanged');
});

watch(function () {
    return props.id;
}, load, { immediate: true });

async function load() {
    isReady.value = false;
    name.value = '';
    password.value = '';
    permissions.value = [];
    loadedPermissions.value = [];
    if (props.id === null) {
        isReady.value = true;
        return;
    }
    try {
        await users.fetch([props.id]);
    } catch (error) {
        //The form stays hidden: the toast says what failed
        toasts.showError(error);
        return;
    }
    const user = users.byId[props.id];
    name.value = user.name;
    permissions.value = user.permissions.slice();
    loadedPermissions.value = user.permissions.slice();
    loadedText.value = getFormText();
    isReady.value = true;
}

//The permissions granted, in the order of PERMISSIONS, whatever order they were picked in
function getGrantedPermissions() {
    const granted = [];
    for (const permission of PERMISSIONS) {
        if (permissions.value.includes(permission)) {
            granted.push(permission);
        }
    }
    return granted;
}

//What the form holds as one text: the same text as loaded when nothing changed
function getFormText() {
    return JSON.stringify({
        name: name.value,
        password: password.value,
        permissions: getGrantedPermissions()
    });
}

//Nobody gives a permission they do not have: its switch only moves for who has it, or for a user that had it, to take
//it away
function canSwitch(permission) {
    return auth.can(permission) || loadedPermissions.value.includes(permission);
}

//A new list each time: the permissions are never changed in place
function setPermission(permission, isOn) {
    if (isOn) {
        permissions.value = [...permissions.value, permission];
        return;
    }
    permissions.value = permissions.value.filter(function (granted) {
        return granted !== permission;
    });
}

//Only called once the rules pass; the API checks the rest and answers by field
async function submit() {
    isSubmitting.value = true;
    try {
        //An empty password is left out: the backend keeps the one it has
        const item = { name: name.value, permissions: getGrantedPermissions() };
        if (password.value !== '') {
            item.password = password.value;
        }
        if (props.id !== null) {
            item.id = props.id;
        }
        const saved = await users.save([item]);
        auth.replaceUser(saved[0]);
        router.push({ name: 'users' });
    } catch (error) {
        toasts.showError(error);
    } finally {
        isSubmitting.value = false;
    }
}

//Cancel leaves the form for the list of users
function goToUsers() {
    router.push({ name: 'users' });
}
</script>
