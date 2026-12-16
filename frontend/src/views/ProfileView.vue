<template>
    <section class="page profile-view container-xxl">
        <div class="header">
            <h1 class="title">{{ t('app.profile.title') }}</h1>
        </div>
        <div class="columns">
            <Form ref="form" class="form" @submit="submit">
                <AppSheet :title="t('app.profile.title')" icon="person">
                    <FieldRow label="app.profile.name" name="name" wide>
                        <GeneralInput
                            v-model="name"
                            name="name"
                            rules="required|max:255"
                            :aria-label="t('app.profile.name')"
                            :custom-validation-texts="{ fieldLabel: 'app.profile.name' }"
                        />
                    </FieldRow>
                </AppSheet>

                <AppSheet
                    :title="t('app.profile.changePassword')"
                    icon="sliders"
                    :intro="t('app.profile.passwordHint')"
                >
                    <FieldRow label="app.profile.currentPassword" name="current_password" wide>
                        <PasswordInput
                            v-model="currentPassword"
                            name="current_password"
                            :aria-label="t('app.profile.currentPassword')"
                            :custom-validation-texts="{ fieldLabel: 'app.profile.currentPassword' }"
                        />
                    </FieldRow>
                    <FieldRow label="app.profile.newPassword" name="password" wide>
                        <PasswordInput
                            v-model="newPassword"
                            name="password"
                            rules="min:6|max:255"
                            :aria-label="t('app.profile.newPassword')"
                            :custom-validation-texts="{ fieldLabel: 'app.profile.newPassword' }"
                        />
                    </FieldRow>
                    <FieldRow label="app.profile.repeatPassword" name="repeat_password" wide>
                        <PasswordInput
                            v-model="repeatPassword"
                            name="repeat_password"
                            :aria-label="t('app.profile.repeatPassword')"
                            :custom-validation-texts="{ fieldLabel: 'app.profile.repeatPassword' }"
                        />
                    </FieldRow>
                </AppSheet>

                <p v-if="errorMessage !== null" class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                    <span>{{ errorMessage }}</span>
                </p>
                <SaveBar
                    :text="saveBarText"
                    :is-lit="isChanged"
                    :is-saving="isSubmitting"
                    :save-text="t('app.profile.save')"
                />
            </Form>
            <ApiKeys />
        </div>
    </section>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { Form } from 'vee-validate';
import AppSheet from '../components/AppSheet.vue';
import ApiKeys from '../components/ApiKeys.vue';
import SaveBar from '../components/SaveBar.vue';
import FieldRow from '../components/form/FieldRow.vue';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import PasswordInput from '@doubledot/dmsc/components/form/inputs/passwordInput.vue';
import { useAuthStore } from '../stores/auth.js';
import { getApiErrorText, translateErrorCode } from '../errorTexts.js';

const { t } = useI18n();
const auth = useAuthStore();
const form = ref(null);
const name = ref(auth.user.name);
const currentPassword = ref('');
const newPassword = ref('');
const repeatPassword = ref('');
const isSubmitting = ref(false);
const isSaved = ref(false);
const errorMessage = ref(null);

//The name or any password box differs from the profile: the save bar lights up
const isChanged = computed(function () {
    if (name.value !== auth.user.name) {
        return true;
    }
    return currentPassword.value !== '' || newPassword.value !== '' || repeatPassword.value !== '';
});

const saveBarText = computed(function () {
    if (isSaved.value && !isChanged.value) {
        return t('app.profile.saved');
    }
    if (isChanged.value) {
        return t('app.form.changed');
    }
    return t('app.form.unchanged');
});

//Only called once the rules pass. The password goes only when the new one is typed; the API wants the current one for it
async function submit() {
    isSaved.value = false;
    errorMessage.value = null;
    if (newPassword.value !== repeatPassword.value) {
        form.value.setErrors({ repeat_password: translateErrorCode('password_mismatch', 'app.validation') });
        return;
    }
    //Any change of the profile asks for the current password
    if (currentPassword.value === '') {
        form.value.setErrors({ current_password: t('crud.profile.needCurrent') });
        return;
    }
    isSubmitting.value = true;
    try {
        const data = { name: name.value, current_password: currentPassword.value };
        if (newPassword.value !== '') {
            data.password = newPassword.value;
        }
        await auth.updateMe(data);
        currentPassword.value = '';
        newPassword.value = '';
        repeatPassword.value = '';
        isSaved.value = true;
    } catch (error) {
        errorMessage.value = getApiErrorText(error);
    } finally {
        isSubmitting.value = false;
    }
}

</script>
