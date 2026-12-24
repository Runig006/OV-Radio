import { useAuthStore } from './stores/auth.js';
import { useEntityStore } from './stores/library.js';
import { FILE_STATUS } from './fileStatus.js';
import { INFO_STATUS } from './infoStatus.js';

//How many rows a picker shows when its text is typed
const SUGGESTIONS = 20;
//SongOrigin of the backend (ov_radio/models/song.py)
const SONG_ORIGIN = {
    UPLOAD: 1,
    PLAYLIST: 2,
    ADDITION: 3
};
//The lowest bit rates to pick, in kbps
const BIT_RATES = [128, 192, 256, 320];
//How far back the songs added are looked for, in days
const ADDED_DAYS = [1, 7, 30];

//The rows of the library that match the text typed, searched by the backend
function makeSearch(kind) {
    return function (query) {
        return useEntityStore(kind).search(query ?? '', SUGGESTIONS);
    };
}

//Only a whole year from 1000 to 9999 is sent; anything else leaves the filter out
function parseYear(text) {
    const trimmed = String(text).trim();
    const pattern = /^\d{4}$/;
    if (!pattern.test(trimmed)) {
        return null;
    }
    const year = Number(trimmed);
    if (year < 1000) {
        return null;
    }
    return year;
}

function formatYear(year) {
    if (year === null || year === undefined) {
        return '';
    }
    return String(year);
}

//Minutes are typed, the backend counts seconds; only whole minutes are sent
function parseMinutes(text) {
    const trimmed = String(text).trim();
    const pattern = /^\d+$/;
    if (!pattern.test(trimmed)) {
        return null;
    }
    return Number(trimmed) * 60;
}

function formatMinutes(seconds) {
    if (seconds === null || seconds === undefined) {
        return '';
    }
    return String(seconds / 60);
}

//A whole count from 0: 0 to 0 is none at all
function parseCount(text) {
    const trimmed = String(text).trim();
    const pattern = /^\d+$/;
    if (!pattern.test(trimmed)) {
        return null;
    }
    return Number(trimmed);
}

function formatCount(count) {
    if (count === null || count === undefined) {
        return '';
    }
    return String(count);
}

//The playlists of the user who is logged in
function readUserId() {
    const auth = useAuthStore();
    return auth.user.id;
}

const YEARS = {
    from: 'from_year',
    to: 'to_year',
    label: 'browse.year',
    parse: parseYear,
    format: formatYear
};

const PLAYABLE = {
    name: 'playable',
    value: true,
    label: 'browse.playable'
};

const WITHOUT_EXTERNAL_ID = {
    name: 'without_external_id',
    value: true,
    label: 'browse.withoutExternalId'
};

const PICK_ARTISTS = {
    name: 'artist_ids',
    kind: 'artists',
    label: 'browse.artists',
    search: makeSearch('artists')
};

const PICK_GENRES = {
    name: 'genre_ids',
    kind: 'genres',
    label: 'browse.genres',
    search: makeSearch('genres')
};

//The filters of each list, for ListFilters.vue: a filter that is off is left out of the query.
//picks: rows searched and picked, several at once, their ids under the name.
//ranges: a from and a to typed under the title of the range, each its own filter, read by parse and shown by format.
//choices: one value picked out of a few, its option text read with the value as count.
//groups: check boxes, each one a filter; value is what it puts, or values the ones it adds to its list; a value that
//is a function is read when the box is ticked.
//opposites: a filter turns off the ones it cannot live with: an artist picked and "no artist" give nothing
export const LIST_FILTERS = {
    songs: {
        picks: [
            PICK_ARTISTS,
            {
                name: 'album_ids',
                kind: 'albums',
                label: 'browse.albums',
                search: makeSearch('albums')
            },
            PICK_GENRES,
            {
                name: 'playlist_ids',
                kind: 'playlists',
                label: 'browse.playlists',
                search: makeSearch('playlists')
            }
        ],
        ranges: [
            YEARS,
            {
                from: 'min_duration',
                to: 'max_duration',
                label: 'browse.duration',
                parse: parseMinutes,
                format: formatMinutes
            }
        ],
        choices: [
            {
                name: 'min_bit_rate',
                label: 'browse.minBitRate',
                optionLabel: 'browse.kbps',
                values: BIT_RATES
            },
            {
                name: 'added_within_days',
                label: 'browse.addedWithin',
                optionLabel: 'browse.lastDays',
                values: ADDED_DAYS
            }
        ],
        groups: [
            {
                label: 'browse.groups.kind',
                isOpen: true,
                items: [
                    {
                        name: 'single',
                        value: true,
                        label: 'browse.single'
                    },
                    {
                        name: 'with_variant',
                        value: true,
                        label: 'browse.withVariant'
                    },
                    {
                        name: 'temporary',
                        value: true,
                        label: 'browse.temporary'
                    },
                    {
                        name: 'deleted',
                        value: true,
                        label: 'browse.deleted'
                    },
                    {
                        name: 'blocked',
                        value: true,
                        label: 'browse.blocked'
                    }
                ]
            },
            {
                label: 'browse.groups.missing',
                isOpen: true,
                items: [
                    {
                        name: 'without_artist',
                        value: true,
                        label: 'browse.withoutArtist'
                    },
                    {
                        name: 'without_genre',
                        value: true,
                        label: 'browse.withoutGenre'
                    },
                    {
                        name: 'without_year',
                        value: true,
                        label: 'browse.withoutYear'
                    },
                    {
                        name: 'without_cover',
                        value: true,
                        label: 'browse.withoutCover'
                    },
                    {
                        name: 'without_playlist',
                        value: true,
                        label: 'browse.withoutPlaylist'
                    },
                    WITHOUT_EXTERNAL_ID,
                    {
                        name: 'without_replaygain',
                        value: true,
                        label: 'browse.withoutReplaygain'
                    }
                ]
            },
            {
                label: 'browse.groups.origin',
                isOpen: false,
                items: [
                    {
                        name: 'origins',
                        values: [SONG_ORIGIN.ADDITION],
                        label: 'browse.origins.addition'
                    },
                    {
                        name: 'origins',
                        values: [SONG_ORIGIN.UPLOAD],
                        label: 'browse.origins.upload'
                    },
                    {
                        name: 'origins',
                        values: [SONG_ORIGIN.PLAYLIST],
                        label: 'browse.origins.playlist'
                    }
                ]
            },
            {
                label: 'browse.groups.fileStatus',
                isOpen: false,
                items: [
                    {
                        name: 'file_statuses',
                        values: [FILE_STATUS.PENDING],
                        label: 'radio.library.fileStatus.1'
                    },
                    {
                        name: 'file_statuses',
                        values: [FILE_STATUS.DOWNLOADING],
                        label: 'radio.library.fileStatus.2'
                    },
                    {
                        name: 'file_statuses',
                        values: [FILE_STATUS.PLACED],
                        label: 'radio.library.fileStatus.3'
                    },
                    {
                        name: 'file_statuses',
                        values: [FILE_STATUS.ALTERED],
                        label: 'radio.library.fileStatus.4'
                    },
                    {
                        name: 'file_statuses',
                        values: [FILE_STATUS.FAILED],
                        label: 'radio.library.fileStatus.5'
                    },
                    {
                        name: 'file_statuses',
                        values: [FILE_STATUS.MISSING],
                        label: 'radio.library.fileStatus.6'
                    },
                    {
                        name: 'file_statuses',
                        values: [FILE_STATUS.REQUESTED],
                        label: 'radio.library.fileStatus.7'
                    }
                ]
            },
            {
                label: 'browse.groups.infoStatus',
                isOpen: true,
                items: [
                    {
                        name: 'info_statuses',
                        values: [INFO_STATUS.PENDING],
                        label: 'radio.library.infoStatus.1'
                    },
                    {
                        name: 'info_statuses',
                        values: [INFO_STATUS.TAGGED],
                        label: 'radio.library.infoStatus.2'
                    },
                    {
                        name: 'info_statuses',
                        values: [INFO_STATUS.FAILED],
                        label: 'radio.library.infoStatus.3'
                    },
                    {
                        name: 'info_statuses',
                        values: [INFO_STATUS.UNSURE],
                        label: 'radio.library.infoStatus.4'
                    }
                ]
            }
        ],
        opposites: {
            artist_ids: ['without_artist'],
            without_artist: ['artist_ids'],
            album_ids: ['single'],
            single: ['album_ids'],
            genre_ids: ['without_genre'],
            without_genre: ['genre_ids'],
            playlist_ids: ['without_playlist'],
            without_playlist: ['playlist_ids'],
            from_year: ['without_year'],
            to_year: ['without_year'],
            without_year: ['from_year', 'to_year']
        }
    },
    artists: {
        picks: [PICK_GENRES],
        ranges: [
            {
                from: 'min_song_count',
                to: 'max_song_count',
                label: 'browse.songCount',
                parse: parseCount,
                format: formatCount
            }
        ],
        choices: [],
        groups: [
            {
                label: 'browse.groups.content',
                isOpen: true,
                items: [PLAYABLE]
            },
            {
                label: 'browse.groups.missing',
                isOpen: true,
                items: [
                    {
                        name: 'without_image',
                        value: true,
                        label: 'browse.withoutImage'
                    },
                    WITHOUT_EXTERNAL_ID
                ]
            }
        ],
        opposites: {}
    },
    albums: {
        picks: [PICK_ARTISTS, PICK_GENRES],
        ranges: [YEARS],
        choices: [],
        groups: [
            {
                label: 'browse.groups.content',
                isOpen: true,
                items: [PLAYABLE]
            },
            {
                label: 'browse.groups.missing',
                isOpen: true,
                items: [
                    {
                        name: 'without_cover',
                        value: true,
                        label: 'browse.withoutCover'
                    },
                    WITHOUT_EXTERNAL_ID
                ]
            }
        ],
        opposites: {}
    },
    genres: {
        picks: [],
        ranges: [],
        choices: [],
        groups: [
            {
                label: 'browse.groups.content',
                isOpen: true,
                items: [PLAYABLE]
            },
            {
                label: 'browse.groups.missing',
                isOpen: true,
                items: [WITHOUT_EXTERNAL_ID]
            }
        ],
        opposites: {}
    },
    playlists: {
        picks: [],
        ranges: [],
        choices: [],
        groups: [
            {
                label: 'browse.groups.owner',
                isOpen: true,
                items: [
                    {
                        name: 'editor_id',
                        value: readUserId,
                        label: 'browse.mine'
                    },
                    {
                        name: 'reader_id',
                        value: readUserId,
                        label: 'browse.shared'
                    },
                    {
                        name: 'not_member_id',
                        value: readUserId,
                        label: 'browse.others'
                    }
                ]
            },
            {
                label: 'browse.groups.visibility',
                isOpen: true,
                items: [
                    {
                        name: 'public',
                        value: true,
                        label: 'browse.public'
                    },
                    {
                        name: 'public',
                        value: false,
                        label: 'browse.private'
                    }
                ]
            },
            {
                label: 'browse.groups.kind',
                isOpen: true,
                items: [
                    {
                        name: 'synced',
                        value: true,
                        label: 'browse.synced'
                    }
                ]
            }
        ],
        opposites: {
            editor_id: ['reader_id', 'not_member_id'],
            reader_id: ['editor_id', 'not_member_id'],
            not_member_id: ['editor_id', 'reader_id']
        }
    }
};
