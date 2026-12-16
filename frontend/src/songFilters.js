//The filters of the song lists, on the songs the front has loaded: the backend lists songs by id only, with no filter.
//query keys: artist_ids, album_ids, genre_ids (lists), single, with_variant, temporary, edited, without_artist, without_genre,
//without_year, without_cover (true), origins, statuses (lists), from_year, to_year; a filter that is off is null or missing

//Whether the song passes every filter that is on; albumsById gives the year of its album
export function songPasses(song, query, albumsById) {
    const album = song.album_id === null ? undefined : albumsById[song.album_id];
    const year = album === undefined ? null : album.year;
    if (isOn(query.artist_ids) && !hasAny(song.artist_ids, query.artist_ids)) {
        return false;
    }
    if (isOn(query.album_ids) && !query.album_ids.includes(song.album_id)) {
        return false;
    }
    if (isOn(query.genre_ids) && !hasAny(song.genre_ids, query.genre_ids)) {
        return false;
    }
    if (query.single === true && song.album_id !== null) {
        return false;
    }
    if (query.with_variant === true && song.variant === null) {
        return false;
    }
    if (query.temporary === true && song.expires_at === null) {
        return false;
    }
    if (query.edited === true && song.manual_edited_at === null) {
        return false;
    }
    if (query.without_artist === true && song.artist_ids.length > 0) {
        return false;
    }
    if (query.without_genre === true && song.genre_ids.length > 0) {
        return false;
    }
    if (query.without_year === true && year !== null) {
        return false;
    }
    if (query.without_cover === true && song.cover !== null && album?.image !== null) {
        return false;
    }
    if (isOn(query.origins) && !query.origins.includes(song.origin)) {
        return false;
    }
    if (isOn(query.statuses) && !query.statuses.includes(song.status)) {
        return false;
    }
    if (typeof query.from_year === 'number' && (year === null || year < query.from_year)) {
        return false;
    }
    if (typeof query.to_year === 'number' && (year === null || year > query.to_year)) {
        return false;
    }
    return true;
}

function isOn(value) {
    return Array.isArray(value) && value.length > 0;
}

function hasAny(ids, wanted) {
    for (const id of ids) {
        if (wanted.includes(id)) {
            return true;
        }
    }
    return false;
}
