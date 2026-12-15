import { defineStore } from 'pinia';
import { ref } from 'vue';
import { addSongs, uploadSongFiles } from '../api/songs.js';

//What the Add page sent in this session, newest first: the links wait for the add worker, which answers through the
//events socket with song_addition.updated; the files answer at once. Each row has a key of its own
export const useAdditionsStore = defineStore('additions', function () {
    const rows = ref([]);
    let nextKey = 0;

    async function addLinks(references) {
        const additions = await addSongs(references);
        prepend(additions.map(function (addition) {
            return { ...addition, key: 'addition-' + addition.id, source: addition.reference };
        }));
    }

    async function addFiles(files) {
        const added = await uploadSongFiles(files);
        prepend(added.map(function (file) {
            return { ...file, key: 'file-' + nextKey++, listed_at: null, known_ids: [], isFile: true };
        }));
    }

    //A link listed by the worker; one sent before a reload is not on the page and is left alone
    function applyUpdate(addition) {
        const index = rows.value.findIndex(function (row) {
            return row.key === 'addition-' + addition.id;
        });
        if (index >= 0) {
            rows.value[index] = { ...addition, key: rows.value[index].key, source: addition.reference };
        }
    }

    function prepend(added) {
        rows.value = added.concat(rows.value);
    }

    function reset() {
        rows.value = [];
    }

    return {
        rows,
        addLinks,
        addFiles,
        applyUpdate,
        reset
    };
});
