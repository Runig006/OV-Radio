import { callApi } from './client.js';

//The radios themselves are read and saved with api/crud.js (kind 'radios'); these are the routes they have of their
//own. A radio is {id, name, mode, public, song_count, is_discovering, discover_ghosts, is_loading_source, can_edit,
//radio_users, party_token}; it has no cover. Each of its discover_ghosts, a song its discover looks for or imports, is
//{title, artists, album, duration}. Each of its radio_users is {user_id, user_name, can_edit}. mode is 'private',
//'public' or 'party'; party_token comes only for its editors

//The songs of a radio in the order of its queue. parameters: {id, cursor, limit}. The backend sends each song with
//radio_origin, how it came into the queue (RADIO_ORIGIN): that belongs to the queue entry, not to the song, so it is
//taken out of the rows here, before they reach the store of the songs. Answers {items: [song rows], origins: {songId:
//origin}, next_cursor, total}
export async function scrollRadioSongs(parameters) {
    const page = await callApi('QUERY', '/api/radios/songs', parameters);
    const items = [];
    const origins = {};
    for (const item of page.items) {
        const { radio_origin: origin, ...song } = item;
        origins[song.id] = origin;
        items.push(song);
    }
    return {
        items: items,
        origins: origins,
        next_cursor: page.next_cursor,
        total: page.total
    };
}

//RadioSongOrigin of the backend (ov_radio/models/radio_song.py): how a song came into the queue
export const RADIO_ORIGIN = {
    HAND: 1,
    SOURCE: 2,
    DISCOVERED: 3
};

//A new radio of the user with the songs the playlist has now, in its order, put by hand: a copy that does not follow
//the playlist. Anybody who sees the playlist may. Answers the radio
export function makeRadioFromPlaylist(playlistId, name) {
    return callApi('POST', '/api/radios/from-playlist', { id: playlistId, name: name });
}

//A new radio of the user with the songs an artist, an album or a genre (kind artists, albums, genres) has now, put by
//hand: an album in its tracklist, an artist or a genre album by album from the oldest. Answers the radio
export function makeRadioFromGroup(kind, groupId, name) {
    const body = {
        kind: kind,
        id: groupId,
        name: name
    };
    return callApi('POST', '/api/radios/from-group', body);
}

//The queue in another order (random, artist, album, title, arrival): the song that is on goes first, the rest after it
export function sortRadioSongs(radioId, order) {
    const body = {
        id: radioId,
        order: order
    };
    return callApi('POST', '/api/radios/songs/sort', body);
}

//The songs go to the end of the queue, by hand; the ones it has already are skipped: {added: n}
export function addRadioSongs(radioId, songIds) {
    return callApi('POST', '/api/radios/songs/add', { id: radioId, song_ids: songIds });
}

//Every entry of the songs leaves the queue and the songs stay in the library: {removed: n}
export function removeRadioSongs(radioId, songIds) {
    return callApi('DELETE', '/api/radios/songs/remove', { id: radioId, song_ids: songIds });
}

//Loads a source into the queue, once: 202 {queued: true}, or {queued: false} when the same one is waiting or running
//for the radio. type and ref are the ones of api/downloads.js; a 422 comes as an ApiError with the text of the backend.
//Needs library.add
export function addRadioSource(radioId, type, ref) {
    return callApi('POST', '/api/radios/sources/add', { id: radioId, type: type, ref: ref });
}

//Queues a discover of count songs (1 to 50) in the radio: 202 {queued: true}, or {queued: false} when one is waiting or
//running for it. module is the name of the only one that suggests them. A 422 says why it cannot run (no songs of its
//own to start from, a module that is off, a count out of limits). The module is asked without the account of any user.
//Needs library.add
export function discoverRadio(radioId, count, module) {
    return callApi('POST', '/api/radios/discover', { id: radioId, count: count, module: module });
}

//The modules that are on and can discover songs for a radio: [{name, has_user_accounts}]; has_user_accounts says
//whether the account of a user changes what it answers. Needs library.add
export function getDiscoverModules() {
    return callApi('QUERY', '/api/radios/discover/modules', {});
}

//Saves the automatic discover of the radio and answers the radio: enabled, below (1 to 20: it runs when fewer songs
//than that are ahead of the one that is on), count (1 to 50), module, the one that suggests, and account, whose
//accounts it is asked with: 'mine' the user who saves, 'none' the accounts of the server, 'keep' the ones it had. Only
//its editors, with library.add
export function saveAutoDiscover(radioId, enabled, below, count, module, account) {
    return callApi('POST', '/api/radios/auto-discover', {
        id: radioId,
        enabled: enabled,
        below: below,
        count: count,
        module: module,
        account: account
    });
}

//The mode of the radio, one of RADIO_MODE: private, public, or a party, open to anybody with its link. Only its editors
//may. Answers the radio. A party keeps the link it has; leaving it kills the link
export function changeRadioMode(radioId, mode) {
    return callApi('POST', '/api/radios/mode', { id: radioId, mode: mode });
}

//A new link for the party; the old one stops working at once. Answers the radio
export function renewPartyLink(radioId) {
    return callApi('POST', '/api/radios/party/renew', { id: radioId });
}

//RadioMode of the backend (ov_radio/models/radio.py)
export const RADIO_MODE = {
    PRIVATE: 'private',
    PUBLIC: 'public',
    PARTY: 'party'
};

//The playback of a radio is {radio_id, song_id, position, is_paused, duration}: position in seconds at the moment of
//the answer, song_id and duration null while the queue is empty. Each call below answers the new state, and only the
//editors of the radio may change it; a 422 says why it cannot be done

//The states of these radios, in the order of the ids
export function readPlayback(radioIds) {
    return callApi('QUERY', '/api/radios/playback', { ids: radioIds });
}

//Without a song it goes on where it was; with one, that entry of the queue plays from its start
export function playRadio(radioId, songId) {
    const body = { id: radioId };
    if (songId !== undefined) {
        body.song_id = songId;
    }
    return callApi('POST', '/api/radios/playback/play', body);
}

export function pauseRadio(radioId) {
    return callApi('POST', '/api/radios/playback/pause', { id: radioId });
}

//The position in seconds of the song that plays
export function seekRadio(radioId, position) {
    return callApi('POST', '/api/radios/playback/seek', { id: radioId, position: position });
}

export function nextRadioSong(radioId) {
    return callApi('POST', '/api/radios/playback/next', { id: radioId });
}

export function previousRadioSong(radioId) {
    return callApi('POST', '/api/radios/playback/previous', { id: radioId });
}
