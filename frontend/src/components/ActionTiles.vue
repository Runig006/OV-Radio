<template>
    <div class="action-tiles">
        <section v-for="group in shownGroups" :key="group.key" class="action-group">
            <h4 class="action-group-title">{{ group.title }}</h4>
            <div class="action-group-tiles">
                <template v-for="action in group.actions" :key="action.key">
                    <a
                        v-if="action.href !== undefined"
                        class="btn btn-secondary action-tile"
                        :href="action.href"
                        :title="action.title"
                        download
                    >
                        <i class="fa-solid" :class="'fa-' + action.icon" aria-hidden="true"></i>
                        <span class="action-tile-label">{{ action.label }}</span>
                    </a>
                    <button
                        v-else
                        type="button"
                        class="btn btn-secondary action-tile"
                        :class="{ loading: action.isBusy === true }"
                        :disabled="action.isBusy === true"
                        :title="action.title"
                        @click="action.run"
                    >
                        <i class="fa-solid" :class="'fa-' + action.icon" aria-hidden="true"></i>
                        <span class="action-tile-label">{{ action.label }}</span>
                    </button>
                </template>
            </div>
        </section>
    </div>
</template>

<script setup>
import { computed } from 'vue';

//Actions as tiles: a big icon with a short name under it, in groups with their title. The whole name is the title of
//the tile. A group without actions is not drawn
const props = defineProps({
    //[{ key, title, actions: [{ key, icon, label, title, run, isBusy }] }]; an action with href is a download link
    groups: {
        type: Array,
        required: true
    }
});

const shownGroups = computed(function () {
    const shown = [];
    for (const group of props.groups) {
        if (group.actions.length > 0) {
            shown.push(group);
        }
    }
    return shown;
});
</script>
