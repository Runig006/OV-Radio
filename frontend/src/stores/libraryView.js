import { defineStore } from 'pinia';
import { ref } from 'vue';

//The kinds whose lists start by name
const KINDS_BY_NAME = ['artists', 'albums', 'genres'];

//What each list page shows is kept here: coming back to a page finds its search, sort and filters as they were left
export const useLibraryViewStore = defineStore('libraryView', function () {
    const states = ref(createStates());

    function createStates() {
        const created = {
            songs: {
                search: '',
                sort: 'created_at',
                direction: 'desc',
                filters: {}
            },
            playlists: {
                search: '',
                filters: {}
            }
        };
        for (const kind of KINDS_BY_NAME) {
            created[kind] = {
                search: '',
                sort: 'name',
                direction: 'asc',
                filters: {}
            };
        }
        return created;
    }

    function setSearch(kind, text) {
        states.value[kind].search = text;
    }

    //The changes are the keys that change; a filter that is null goes off
    function setFilters(kind, changes) {
        const filters = { ...states.value[kind].filters };
        for (const [name, value] of Object.entries(changes)) {
            if (value === null) {
                delete filters[name];
            } else {
                filters[name] = value;
            }
        }
        states.value[kind].filters = filters;
    }

    function reset() {
        states.value = createStates();
    }

    return { states, setSearch, setFilters, reset };
});
