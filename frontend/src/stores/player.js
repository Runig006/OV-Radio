import { defineStore } from 'pinia';
import { ref } from 'vue';
import { nextRadioSong, pauseRadio, playRadio, previousRadioSong, readPlayback, seekRadio } from '../api/radios.js';
import { handleAppError } from '../errors.js';
import { useToastStore } from './toasts.js';
import { useWsStore } from './ws.js';

//The key of the radio this browser listens to: it keeps its state alive when no page shows that radio
const LISTENING_KEY = 'listening';

//The playback of the radios the pages show, as the server says it, and the controls that change it. It has no sound:
//the one audio element is in components/RadioListener.vue, which plays the radio this browser listens to. The state
//comes from the WS (kind 'playback') and from the answers of the controls. A state is {radio_id, song_id, position,
//is_paused, duration}, plus receivedAt, the performance.now() of the moment it was read, so a page can tell how far a
//song that plays has gone since
export const usePlayerStore = defineStore('player', function () {
    const ws = useWsStore();
    const toasts = useToastStore();
    //The state of each radio the pages showed, by radio id
    const states = ref({});
    //The radio this browser listens to, one at a time; null when it listens to none
    const listeningRadioId = ref(null);
    //The time of the file while it sounds here
    const listeningTime = ref(0);
    //The ids each page shows, by the name of the page
    const shown = {};
    //An answer older than one already kept is ignored: each read has its number, taken before it asks
    let lastSequence = 0;
    const keptSequences = {};

    //The WS says which radios changed; after a reconnect it says none, and then all the ones that matter are read again
    ws.listen('playback', onPlayback);

    //The radios a page shows, read once; a page that grows tells only the new ones again
    function show(key, radioIds) {
        const known = shown[key] ?? [];
        const fresh = [];
        for (const id of radioIds) {
            if (!known.includes(id)) {
                fresh.push(id);
            }
        }
        shown[key] = radioIds;
        return read(fresh);
    }

    //A radio no page shows is forgotten: its state would be old when a page shows it again
    function hide(key) {
        delete shown[key];
        const ids = listShownIds();
        for (const id of Object.keys(states.value)) {
            if (!ids.includes(Number(id))) {
                delete states.value[id];
            }
        }
    }

    //The radios the pages show
    function listShownIds() {
        const ids = [];
        for (const pageIds of Object.values(shown)) {
            for (const id of pageIds) {
                if (!ids.includes(id)) {
                    ids.push(id);
                }
            }
        }
        return ids;
    }

    function onPlayback(change) {
        const wanted = listShownIds();
        let ids = wanted;
        if (change.saved.length !== 0) {
            ids = [];
            for (const id of change.saved) {
                if (wanted.includes(id)) {
                    ids.push(id);
                }
            }
        }
        read(ids).catch(handleAppError);
    }

    //One QUERY for all the ids
    async function read(radioIds) {
        if (radioIds.length === 0) {
            return;
        }
        lastSequence += 1;
        const sequence = lastSequence;
        const answered = await readPlayback(radioIds);
        for (const state of answered) {
            put(state, sequence);
        }
    }

    function put(state, sequence) {
        if (keptSequences[state.radio_id] !== undefined && keptSequences[state.radio_id] > sequence) {
            return;
        }
        keptSequences[state.radio_id] = sequence;
        states.value[state.radio_id] = {
            ...state,
            receivedAt: performance.now()
        };
    }

    //The radio is read even when no page shows it, and its sound starts in the listener
    async function startListening(radioId) {
        listeningRadioId.value = radioId;
        try {
            await show(LISTENING_KEY, [radioId]);
        } catch (error) {
            toasts.showError(error);
        }
    }

    function stopListening() {
        listeningRadioId.value = null;
        hide(LISTENING_KEY);
    }

    //Asks the server and keeps the state it answers; what it refuses goes to a toast as it comes
    async function control(request) {
        lastSequence += 1;
        const sequence = lastSequence;
        try {
            put(await request(), sequence);
        } catch (error) {
            toasts.showError(error);
        }
    }

    //Without a song it goes on where it was
    function play(radioId, songId) {
        return control(function () {
            return playRadio(radioId, songId);
        });
    }

    function pause(radioId) {
        return control(function () {
            return pauseRadio(radioId);
        });
    }

    function seek(radioId, position) {
        return control(function () {
            return seekRadio(radioId, position);
        });
    }

    function next(radioId) {
        return control(function () {
            return nextRadioSong(radioId);
        });
    }

    function previous(radioId) {
        return control(function () {
            return previousRadioSong(radioId);
        });
    }

    return {
        states,
        listeningRadioId,
        listeningTime,
        show,
        hide,
        read,
        startListening,
        stopListening,
        play,
        pause,
        seek,
        next,
        previous
    };
});
