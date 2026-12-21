//FileStatus of the songs of the backend (ov_radio/models/song.py)
export const FILE_STATUS = {
    PENDING: 1,
    DOWNLOADING: 2,
    PLACED: 3,
    ALTERED: 4,
    FAILED: 5,
    MISSING: 6,
    REQUESTED: 7
};

//The statuses of a song whose file is in the catalog: it plays, downloads and cuts. ALTERED is one saved with changes the
//file does not have yet, a moment until the backend writes them
export const CATALOG_FILE_STATUSES = [FILE_STATUS.PLACED, FILE_STATUS.ALTERED];
