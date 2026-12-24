import { callApi } from './client.js';

//The party of a radio: whoever has its link listens, without a session. These calls never ask for one; a link that is dead is a
//404 for every call. The token is the secret of the link

//How many songs of the queue come in one answer
export const PARTY_PAGE_SIZE = 500;

function buildPartyPath(token) {
    return '/api/party/' + encodeURIComponent(token);
}

//{name, song_count}
export function getParty(token) {
    return callApi('GET', buildPartyPath(token));
}

//The queue in order. parameters: {cursor, limit}. Answers {items, next_cursor, total}; each song is {id, title, variant,
//artists: [names], album, duration, has_cover, is_playable}
export function scrollPartySongs(token, parameters) {
    return callApi('QUERY', buildPartyPath(token) + '/songs', parameters);
}

//The file of a song, for the audio element to play with ranges
export function buildPartyFileUrl(token, songId) {
    return buildPartyPath(token) + '/songs/' + songId + '/file';
}

//The cover of a song that has one
export function buildPartyCoverUrl(token, songId) {
    return buildPartyPath(token) + '/songs/' + songId + '/cover';
}
