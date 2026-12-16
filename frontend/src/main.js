import { createApp } from 'vue';
import { createPinia } from 'pinia';
import '@fontsource/saira/500.css';
import '@fontsource/saira/600.css';
import '@fontsource/saira/700-italic.css';
import '@fontsource/vt323/400.css';
import '@fortawesome/fontawesome-free/css/fontawesome.min.css';
import '@fortawesome/fontawesome-free/css/solid.min.css';
import '@fortawesome/fontawesome-free/css/brands.min.css';
import { i18n } from './i18n.js';
import './validation.js';
import './scss/app.scss';
import App from './App.vue';
import { setUnauthorizedHandler } from './api/client.js';
import { handleAppError, handleUnauthorized } from './errors.js';
import { router } from './router.js';

const app = createApp(App);
app.use(createPinia());
app.use(router);
app.use(i18n);
//What a handler throws, also a rejected promise, lands here
app.config.errorHandler = handleAppError;
//A 401 of any call means the session is gone: back to the login
setUnauthorizedHandler(handleUnauthorized);
app.mount('#app');
