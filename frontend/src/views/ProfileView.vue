<template>
    <section class="page profile-view container-xxl">
        <PageHeader :title="t('app.profile.title')" />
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

                <SaveBar
                    :text="saveBarText"
                    :is-lit="isChanged"
                    :is-saving="isSubmitting"
                    :save-text="t('app.profile.save')"
                />
            </Form>
            <ApiKeys />
            <ExternalAccounts scope="user" />
        </div>
    </section>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { Form } from 'vee-validate';
import AppSheet from '../components/AppSheet.vue';
import ApiKeys from '../components/ApiKeys.vue';
import ExternalAccounts from '../components/ExternalAccounts.vue';
import SaveBar from '../components/SaveBar.vue';
import FieldRow from '../components/form/FieldRow.vue';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import PasswordInput from '@doubledot/dmsc/components/form/inputs/passwordInput.vue';
import { useAuthStore } from '../stores/auth.js';
import { translateErrorCode } from '../errorTexts.js';
import { useToastStore } from '../stores/toasts.js';
import PageHeader from '../components/PageHeader.vue';

const { t } = useI18n();
const auth = useAuthStore();
const toasts = useToastStore();
const form = ref(null);
const name = ref(auth.user.name);
const currentPassword = ref('');
const newPassword = ref('');
const repeatPassword = ref('');
const isSubmitting = ref(false);
const isSaved = ref(false);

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

//Only called once the rules pass. The password goes only when the new one is typed; the API wants the current one for
//it
async function submit() {
    isSaved.value = false;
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
        toasts.showError(error);
    } finally {
        isSubmitting.value = false;
    }
}

</script>
