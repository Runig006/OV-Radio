import { createI18n } from 'vue-i18n'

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

//Switches the texts and the lang of <html>; a locale the front does not ship is ignored
export function applyLanguage(locale) {
  if (availablesLocales.includes(locale) == false) {
    return;
  }
  i18n.global.locale.value = locale;
  document.documentElement.setAttribute("lang", locale);
}

//Adds the texts of the modules to each locale, keeping the ones already there
export function addModuleTexts(textsByLocale) {
  for (const locale of Object.keys(textsByLocale)) {
    i18n.global.mergeLocaleMessage(locale, textsByLocale[locale]);
  }
}

//The text of a key in the current locale, or the fallback when there is none
export function textOr(key, fallback) {
  if (i18n.global.te(key)) {
    return i18n.global.t(key);
  }
  return fallback;
}

//The name of a module as it is shown: its own name in the current locale, else the raw one
export function moduleLabel(moduleName) {
  return textOr(moduleName + '.module_name', moduleName);
}

export function loadLocaleMessages() {
  //The vendored DMSc texts first, the app's own over them
  //The default export: a key like "new" or "delete" has no export of its own
  const deFlocales = import.meta.glob('~doubledot/dmsc/locales/*/*.json', { eager: true, import: 'default' });
  const cuFlocales = import.meta.glob('@/locales/*/*.json', { eager: true, import: 'default' });
  const locales = { ...deFlocales, ...cuFlocales };
  const messages = {};
  for (const key of Object.keys(locales)) {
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
  }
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
