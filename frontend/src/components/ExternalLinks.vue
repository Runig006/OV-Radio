<template>
    <ul v-if="links.length > 0" class="external-links">
        <li v-for="link in links" :key="link.provider">
            <a
                class="link"
                :href="link.url"
                target="_blank"
                rel="noopener"
                :title="getProviderLabel(link.provider)"
                :aria-label="getProviderLabel(link.provider)"
            >
                <i :class="link.icon" aria-hidden="true"></i>
            </a>
        </li>
    </ul>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { linksOf } from '../externalLinks.js';

//A row of icons, one per service an entity is on; the address of each is in its external id
const props = defineProps({
    externalIds: { type: Array, required: true },
    //songs, artists, albums or genres: the address of some services depends on it
    kind: { type: String, default: null }
});

const { t, locale } = useI18n();

const links = computed(function () {
    return linksOf(props.externalIds, locale.value, props.kind);
});

//The name of a service; its key is a domain, so it goes in brackets
function getProviderLabel(provider) {
    return t("app.links['" + provider + "']");
}
</script>
