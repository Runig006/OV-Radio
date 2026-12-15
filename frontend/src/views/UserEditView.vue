<template>
    <section class="user-edit-view">
        <p v-if="loadError !== null" class="notice">
            <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
            <span>{{ getApiErrorText(loadError) }}</span>
        </p>
        <Form v-else-if="isReady" ref="form" class="form" @submit="submit">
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
                    :name="'permission.' + permission"
                >
                    <CheckBoxInput
                        :model-value="permissions.includes(permission)"
                        :name="'permission.' + permission"
                        :aria-label="t('app.permissions.' + permission)"
                        :custom-validation-texts="{ fieldLabel: 'app.permissions.' + permission }"
                        switch
                        @update:model-value="setPermission(permission, $event)"
                    />
                </FieldRow>
            </AppSheet>

            <p v-if="errorMessage !== null" class="notice">
                <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                <span>{{ errorMessage }}</span>
            </p>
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
import CheckBoxInput from '../components/form/CheckBoxInput.vue';
import FieldRow from '../components/form/FieldRow.vue';
import GeneralInput from '../components/form/GeneralInput.vue';
import PasswordInput from '../components/form/PasswordInput.vue';
import { INVALID_DATA_STATUS } from '../api/client.js';
import { useUsersStore } from '../stores/users.js';
import { getApiErrorText, translateErrorCode } from '../errorTexts.js';

//Every Permission value, in the order the rows show them
const PERMISSIONS = ['library.view', 'library.manage', 'downloads.manage', 'playlists.manage', 'users.manage'];
//The errors of these go under their field; the rest, like last_admin, under the form
const FORM_FIELDS = ['name', 'password'];

const props = defineProps({
    //null creates a user
    id: { type: Number, default: null }
});

const { t } = useI18n();
const router = useRouter();
const users = useUsersStore();
const form = ref(null);
const name = ref('');
const password = ref('');
//The permission values picked in the switches
const permissions = ref([]);
//What the form held when it was loaded, as getFormText() writes it
const loadedText = ref('');
const isReady = ref(false);
const isSubmitting = ref(false);
const loadError = ref(null);
const errorMessage = ref(null);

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
    loadError.value = null;
    name.value = '';
    password.value = '';
    permissions.value = [];
    if (props.id === null) {
        isReady.value = true;
        return;
    }
    try {
        await users.loadUser(props.id);
    } catch (error) {
        loadError.value = error;
        throw error;
    }
    const user = users.usersById[props.id];
    name.value = user.name;
    permissions.value = user.permissions.slice();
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
    errorMessage.value = null;
    try {
        await users.saveUser(props.id, { name: name.value, password: password.value, permissions: getGrantedPermissions() });
        router.push({ name: 'users' });
    } catch (error) {
        if (error.statusCode !== INVALID_DATA_STATUS) {
            errorMessage.value = getApiErrorText(error);
            return;
        }
        showErrors(error.errors);
    } finally {
        isSubmitting.value = false;
    }
}

function showErrors(errors) {
    const fieldTexts = {};
    const messages = [];
    for (const [field, code] of Object.entries(errors)) {
        if (FORM_FIELDS.includes(field)) {
            fieldTexts[field] = translateErrorCode(code, 'app.validation');
        } else {
            messages.push(translateErrorCode(code, 'app.validation'));
        }
    }
    form.value.setErrors(fieldTexts);
    errorMessage.value = messages.length > 0 ? messages.join(' ') : null;
}

//Cancel leaves the form for the list of users
function goToUsers() {
    router.push({ name: 'users' });
}
</script>
