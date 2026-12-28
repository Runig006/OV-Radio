import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { SONG_STATUS } from './songStatus.js';
import { useArtistsStore } from './stores/library.js';

//The shells of the palette
const SHELLS = 8;
const SECONDS_IN_MINUTE = 60;
const MS_IN_SECOND = 1000;
//What the LCD tag on the cover window says while the song is not ready; the tone sets its colour and the disc's motion
const TAGS = {
    [SONG_STATUS.DOWNLOADING]: { text: 'app.songCard.tags.downloading', tone: 'busy', blink: true },
    [SONG_STATUS.TAG_PENDING]: { text: 'app.songCard.tags.tagging', tone: 'tagging', blink: true },
    [SONG_STATUS.FAILED]: { text: 'app.songCard.tags.failed', tone: 'failed', blink: false },
    [SONG_STATUS.TAG_FAILED]: {
        text: 'app.songCard.tags.tagFailed',
        tone: 'failed',
        blink: false
    },
    [SONG_STATUS.MISSING]: { text: 'crud.songCard.missing', tone: 'failed', blink: false },
    [SONG_STATUS.TAG_UNSURE]: { text: 'app.songCard.tags.unsure', tone: 'unsure', blink: false }
};
//What the label says instead of the artists while the song is not ready
export const STATUS_TEXTS = {
    [SONG_STATUS.DOWNLOADING]: 'app.songStatus.downloading',
    [SONG_STATUS.TAG_PENDING]: 'app.songStatus.tagPending',
    [SONG_STATUS.FAILED]: 'app.songStatus.failed',
    [SONG_STATUS.MISSING]: 'crud.songStatus.missing'
};

//The class of the shell of a song: its id picks one of the palette, a failed one (download or tagging) takes the grey
export function getSongShellClass(song) {
    if (
        song.status === SONG_STATUS.FAILED ||
        song.status === SONG_STATUS.TAG_FAILED ||
        song.status === SONG_STATUS.MISSING
    ) {
        return 'ov-shell-failed';
    }
    return getShellClass(song.id);
}

//The class of the shell of a radio: its id picks one of the palette; it is not stored
export function getRadioShellClass(radio) {
    return getShellClass(radio.id);
}

//What a saved speaker is called: its label, or the name the speaker says when it has none
export function getSpeakerName(speaker) {
    if (speaker.label === null) {
        return speaker.name;
    }
    return speaker.label;
}

//What goes in small under the shown name of a saved speaker: the text, after the name the speaker says when its label
//hides it
export function buildSpeakerSubText(speaker, text) {
    if (speaker.label === null) {
        return text;
    }
    return speaker.name + ' · ' + text;
}

//The class of a shell of the palette for a number: the id of a song or a radio, the place of a ghost
export function getShellClass(number) {
    return 'ov-shell-' + (number % SHELLS);
}

//The names of the artists of a song the store has, separated by commas; the unknown text when it has none
export function joinArtistNames(song, artists, unknownText) {
    const names = [];
    for (const artistId of song.artist_ids) {
        if (artists.byId[artistId] !== undefined) {
            names.push(artists.byId[artistId].name);
        }
    }
    if (names.length === 0) {
        return unknownText;
    }
    return names.join(', ');
}

//Seconds into m:ss
export function formatDuration(seconds) {
    const whole = Math.floor(seconds);
    const minutes = Math.floor(whole / SECONDS_IN_MINUTE);
    return minutes + ':' + String(whole % SECONDS_IN_MINUTE).padStart(2, '0');
}

//Where the song of a playback state is for the server at a moment, a performance.now(): its position, plus what passed
//since it was read while it plays
export function getPlaybackPosition(state, at) {
    let position = state.position;
    if (!state.is_paused) {
        position += (at - state.receivedAt) / MS_IN_SECOND;
    }
    return position;
}

//What a hint or a found song says besides its title: its artists, its album and its length, the ones it has
export function hintFactsText(song) {
    const facts = [];
    if (song.artists.length > 0) {
        facts.push(song.artists.join(', '));
    }
    if (song.album !== null) {
        facts.push(song.album);
    }
    if (song.duration !== null) {
        facts.push(formatDuration(song.duration));
    }
    return facts.join(' · ');
}

//What a MiniDisc and the card around it say of a song: its tag, the reason it failed, its artists and the line of its
//label. getSong gives the song at the moment of reading, so the texts follow it
export function useSongDisplay(getSong) {
    const { t, te } = useI18n();
    const artists = useArtistsStore();

    const tag = computed(function () {
        return TAGS[getSong().status] ?? null;
    });

    //Only for a failed song: the reason in words, the generic text when there is none
    const failureText = computed(function () {
        const song = getSong();
        if (song.status !== SONG_STATUS.FAILED && song.status !== SONG_STATUS.TAG_FAILED) {
            return null;
        }
        const prefix = song.status === SONG_STATUS.TAG_FAILED ? 'app.tagFailures.' : 'app.downloadFailures.';
        const fallback = song.status === SONG_STATUS.TAG_FAILED ? 'app.songStatus.tagFailed' : 'app.songStatus.failed';
        const failure = song.failure;
        if (!failure) {
            return t(fallback);
        }
        const key = prefix + failure.reason;
        return te(key) ? t(key) : t(fallback);
    });

    const artistNames = computed(function () {
        return joinArtistNames(getSong(), artists, t('app.library.unknownArtist'));
    });

    //While it is not ready, what is going on with it instead of the artists
    const subtitle = computed(function () {
        if (failureText.value !== null) {
            return failureText.value;
        }
        if (STATUS_TEXTS[getSong().status] !== undefined) {
            return t(STATUS_TEXTS[getSong().status]);
        }
        return artistNames.value;
    });

    const subtitleClass = computed(function () {
        if (tag.value === null) {
            return '';
        }
        return tag.value.tone;
    });

    return {
        tag,
        failureText,
        artistNames,
        subtitle,
        subtitleClass
    };
}
