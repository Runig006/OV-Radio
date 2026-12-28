//No answer at all from the API: no network, or the server is down
export const NO_CONNECTION_STATUS = 0;
export const UNAUTHORIZED_STATUS = 401;
//The login of an address that failed too many times: it has to wait
export const TOO_MANY_REQUESTS_STATUS = 429;

export class ApiError extends Error {
    constructor(statusCode, detail, errors) {
        super('API error ' + statusCode);
        this.statusCode = statusCode;
        this.detail = detail;
        //For a 422, an error code by field: {'sources.0.url': 'mix'}
        this.errors = errors ?? {};
    }
}

//What to do when a call is answered 401 outside the login itself: the session is gone, so the front goes to the login.
//It is set by main.js, as the router cannot be imported from here
let onUnauthorized = null;
//Calls whose 401 is an answer of their own: wrong credentials, or nobody logged in yet
const OPEN_PATHS = ['/api/auth/login', '/api/auth/me'];

export function setUnauthorizedHandler(handler) {
    onUnauthorized = handler;
}

export async function callApi(method, path, body) {
    const options = { method: method, headers: {} };
    //A form with files goes as is: the browser writes its multipart type with the boundary. A file is the body itself,
    //with its own type
    if (body instanceof FormData) {
        options.body = body;
    } else if (body instanceof Blob) {
        options.headers['Content-Type'] = body.type === '' ? 'application/octet-stream' : body.type;
        options.body = body;
    } else if (body !== undefined) {
        options.headers['Content-Type'] = 'application/json';
        options.body = JSON.stringify(body);
    }
    let response;
    try {
        response = await fetch(path, options);
    } catch (error) {
        throw new ApiError(NO_CONNECTION_STATUS, error.message);
    }
    if (!response.ok) {
        const apiError = await readApiError(response);
        if (apiError.statusCode === UNAUTHORIZED_STATUS && onUnauthorized !== null && !OPEN_PATHS.includes(path)) {
            onUnauthorized();
        }
        throw apiError;
    }
    if (response.status === 204) {
        return null;
    }
    return await response.json();
}

//Skips the empty values: an empty search is no search. An array repeats its name: {id: [1, 2]} is id=1&id=2
export function buildQuery(parameters) {
    const query = new URLSearchParams();
    for (const [name, value] of Object.entries(parameters)) {
        const values = Array.isArray(value) ? value : [value];
        for (const item of values) {
            if (item !== null && item !== undefined && item !== '') {
                query.append(name, item);
            }
        }
    }
    return query.toString();
}

async function readApiError(response) {
    //FastAPI answers {detail}; a proxy in front of it may answer with a page of its own
    const contentType = response.headers.get('Content-Type');
    if (contentType === null || !contentType.startsWith('application/json')) {
        return new ApiError(response.status, response.statusText);
    }
    const content = await response.json();
    return new ApiError(response.status, content.detail, content.errors);
}
