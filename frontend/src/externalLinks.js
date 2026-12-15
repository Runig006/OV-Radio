//The icon of each service, in the order its links are shown; the address of each comes from the API, in the url of
//the external id
const ICONS = {
    wikipedia: 'fa-brands fa-wikipedia-w',
    website: 'fa-solid fa-globe',
    spotify: 'fa-brands fa-spotify',
    deezer: 'fa-brands fa-deezer',
    apple_music: 'fa-brands fa-apple',
    tidal: 'fa-brands fa-tidal',
    amazon_music: 'fa-brands fa-amazon',
    amazon: 'fa-brands fa-amazon',
    youtube: 'fa-brands fa-youtube',
    bandcamp: 'fa-brands fa-bandcamp',
    soundcloud: 'fa-brands fa-soundcloud',
    discogs: 'fa-solid fa-record-vinyl',
    allmusic: 'fa-solid fa-compact-disc',
    lastfm: 'fa-brands fa-lastfm',
    wikidata: 'fa-solid fa-barcode',
    musicbrainz: 'fa-solid fa-brain'
};

//The links of an entity, in the order of ICONS and one per service; of its Wikipedia articles, the one in the
//language, else the English one. An id without an icon or without an address is left out
export function linksOf(externalIds, language) {
    const chosen = {};
    for (const externalId of externalIds) {
        if (ICONS[externalId.provider] === undefined || !externalId.url) {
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
                url: externalId.url
            });
        }
    }
    return links;
}

function betterArticle(candidate, known, language) {
    if (candidate.provider !== 'wikipedia') {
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
