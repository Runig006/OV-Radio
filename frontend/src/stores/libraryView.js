import { defineStore } from 'pinia';
import { ref } from 'vue';

//What each page of the library shows is kept here: coming back to a page finds its search, sort and filters as they were left
export const useLibraryViewStore = defineStore('libraryView', function () {
    const states = ref({
        songs: { search: '', sort: 'created_at', direction: 'desc', filters: {} },
        artists: { search: '', sort: 'name', direction: 'asc' },
        albums: { search: '', sort: 'name', direction: 'asc' },
        genres: { search: '', sort: 'name', direction: 'asc' }
    });

    function reset() {
        states.value.songs = { search: '', sort: 'created_at', direction: 'desc', filters: {} };
        for (const kind of ['artists', 'albums', 'genres']) {
            states.value[kind] = { search: '', sort: 'name', direction: 'asc' };
        }
    }

    return { states, reset };
});
