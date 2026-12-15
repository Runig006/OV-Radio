import { createI18n } from 'vue-i18n'
import { callApi } from './api/client.js';

export const defaultLocale = import.meta.env.VITE_I18N_DEFAULT_LOCALE ?? 'es';
//The locales the front ships; VITE_I18N_LOCALES can add to them but never leaves one out
const shippedLocales = ['es', 'en'];
export const availablesLocales = import.meta.env.VITE_I18N_LOCALES
  ? [...new Set([...shippedLocales, ...import.meta.env.VITE_I18N_LOCALES.split(',')])]
  : shippedLocales;
export const messages = loadLocaleMessages();

//Select by the browser
let lang = navigator.language || navigator.userLanguage;

//Select by URL
let part = location.pathname.split("/")[1] ?? "";
if (part.length == 2 || part.length == 5) {
  lang = part;
}

//Check if the select is usefull
if (availablesLocales.includes(lang) == false) {
  lang = defaultLocale;
}

document.documentElement.setAttribute("lang", lang);
export const i18n = createI18n({
  legacy: false,
  locale: lang,
  fallbackLocale: defaultLocale,
  messages: messages,
  globalInjection: true,
  
  missingWarn: false, 
  fallbackWarn: false,
});

//How long the first screen waits for the system language before it is drawn anyway
const SYSTEM_LANGUAGE_TIMEOUT_MS = 3000;

//The language of the system from GET /api/system; without an answer the browser and URL choice above stays
export async function loadSystemLanguage() {
  let timer = null;
  const timeout = new Promise(function (resolve) {
    timer = setTimeout(resolve, SYSTEM_LANGUAGE_TIMEOUT_MS, null);
  });
  try {
    const system = await Promise.race([callApi('GET', '/api/system'), timeout]);
    if (system !== null) {
      applyLanguage(system.language);
    }
  } catch {
    //No answer: keep the locale chosen above
  } finally {
    clearTimeout(timer);
  }
}

//Switches the texts and the lang of <html>; a locale the front does not ship is ignored
export function applyLanguage(locale) {
  if (availablesLocales.includes(locale) == false) {
    return;
  }
  i18n.global.locale.value = locale;
  document.documentElement.setAttribute("lang", locale);
}

export function loadLocaleMessages() {
  const locales = import.meta.glob('@/locales/*/*.json', { eager: true });
  const messages = {};
  Object.keys(locales).forEach(key => {
    const matched = key.match(/\/([a-z]+)\/([a-z]+).json/i);
    if (matched && matched.length > 2) {
      const locale = matched[1];
      const type = matched[2];
      if (messages[locale] == null) {
        messages[locale] = {};
      }
      if (messages[locale][type] == null) {
        messages[locale][type] = {};
      }
      messages[locale][type] = { ...messages[locale][type], ...locales[key] };
    }
  });
  return messages
}

export function setI18nLanguage(i18n, locale) {
  if (i18n.global) {
    i18n = i18n.global;
  }
  if (i18n.mode === 'legacy') {
    i18n.locale = locale
  } else {
    i18n.locale.value = locale
  }
  document.querySelector('html').setAttribute('lang', locale)
}
