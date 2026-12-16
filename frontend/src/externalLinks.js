//The icon of each service by its domain (website has none), in the order its links are shown; the backend keeps only the
//id of each service, the address is built here
const ICONS = {
    'wikipedia.org': 'fa-brands fa-wikipedia-w',
    website: 'fa-solid fa-globe',
    'spotify.com': 'fa-brands fa-spotify',
    'deezer.com': 'fa-brands fa-deezer',
    'music.apple.com': 'fa-brands fa-apple',
    'tidal.com': 'fa-brands fa-tidal',
    'music.amazon.com': 'fa-brands fa-amazon',
    'amazon.com': 'fa-brands fa-amazon',
    'youtube.com': 'fa-brands fa-youtube',
    'bandcamp.com': 'fa-brands fa-bandcamp',
    'soundcloud.com': 'fa-brands fa-soundcloud',
    'discogs.com': 'fa-solid fa-record-vinyl',
    'allmusic.com': 'fa-solid fa-compact-disc',
    'last.fm': 'fa-brands fa-lastfm',
    'wikidata.org': 'fa-solid fa-barcode'
};

//What kind of Spotify page each kind of entity has
const SPOTIFY_PAGES = { songs: 'track', artists: 'artist', albums: 'album' };

//The address of an external id: the id itself when it is a whole URL, else the pattern of the services known; null when
//there is no address to give. kind is songs, artists, albums or genres
function addressOf(externalId, kind) {
    if (/^https?:\/\//.test(externalId.external_id)) {
        return externalId.external_id;
    }
    if (externalId.provider === 'youtube.com' && kind === 'songs') {
        return 'https://www.youtube.com/watch?v=' + externalId.external_id;
    }
    if (externalId.provider === 'spotify.com' && SPOTIFY_PAGES[kind] !== undefined) {
        return 'https://open.spotify.com/' + SPOTIFY_PAGES[kind] + '/' + externalId.external_id;
    }
    return null;
}

//The links of an entity, in the order of ICONS and one per service; of its Wikipedia articles, the one in the
//language, else the English one. An id without an icon or without an address is left out
export function linksOf(externalIds, language, kind) {
    const chosen = {};
    for (const externalId of externalIds) {
        if (ICONS[externalId.provider] === undefined || addressOf(externalId, kind) === null) {
            continue;
        }
        const known = chosen[externalId.provider];
        if (known === undefined || betterArticle(externalId, known, language)) {
            chosen[externalId.provider] = externalId;
        }
    }
    const links = [];
    for (const [provider, icon] of Object.entries(ICONS)) {
        const externalId = chosen[provider];
        if (externalId !== undefined) {
            links.push({
                provider: provider,
                icon: icon,
                url: addressOf(externalId, kind)
            });
        }
    }
    return links;
}

function betterArticle(candidate, known, language) {
    if (candidate.provider !== 'wikipedia.org') {
        return false;
    }
    return articleRank(candidate, language) > articleRank(known, language);
}

//The article in the language first, then the English one, then any other
function articleRank(externalId, language) {
    const articleLanguage = externalId.extras?.language;
    if (articleLanguage === language) {
        return 2;
    }
    return articleLanguage === 'en' ? 1 : 0;
}
