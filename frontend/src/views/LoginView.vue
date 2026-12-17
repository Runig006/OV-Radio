<template>
    <section class="login-view">
        <Form class="panel" @submit="submit">
            <div class="bezel">
                <h1 class="screen">
                    <img class="logo" src="../assets/brand/ov-radio-lcd.svg" :alt="t('app.title')">
                </h1>
            </div>
            <GeneralInput v-model="name" name="name" label="app.login.name" rules="required" />
            <PasswordInput v-model="password" name="password" label="app.login.password" rules="required" />
            <p v-if="errorMessage !== null" class="error">{{ errorMessage }}</p>
            <button type="submit" class="btn btn-primary" :class="{ loading: isSubmitting }" :disabled="isSubmitting">
                {{ t('app.login.submit') }}
            </button>
        </Form>
        <p class="made-by">
            {{ t('app.login.madeBy') }}
            <img class="made-by-logo" src="../assets/brand/ov6-dark.svg" alt="OV6">
        </p>
    </section>
</template>

<script setup>
import { ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import { Form } from 'vee-validate';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import PasswordInput from '@doubledot/dmsc/components/form/inputs/passwordInput.vue';
import { UNAUTHORIZED_STATUS } from '../api/client.js';
import { useAuthStore } from '../stores/auth.js';
import { getApiErrorText } from '../errorTexts.js';

const { t } = useI18n();
const router = useRouter();
const auth = useAuthStore();
const name = ref('');
const password = ref('');
const isSubmitting = ref(false);
const errorMessage = ref(null);

//Only called once the rules pass
async function submit() {
    isSubmitting.value = true;
    errorMessage.value = null;
    try {
        await auth.login(name.value, password.value);
        router.push({ name: 'library-songs' });
    } catch (error) {
        if (error.statusCode === UNAUTHORIZED_STATUS) {
            errorMessage.value = t('app.login.wrong');
        } else {
            errorMessage.value = getApiErrorText(error);
        }
    } finally {
        isSubmitting.value = false;
    }
}
</script>
