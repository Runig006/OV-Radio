import { createRouter, createWebHashHistory } from 'vue-router';
import { useAuthStore } from './stores/auth.js';
import AddView from './views/AddView.vue';
import DuplicatesView from './views/DuplicatesView.vue';
import LibraryGroupView from './views/LibraryGroupView.vue';
import LibraryView from './views/LibraryView.vue';
import LoginView from './views/LoginView.vue';
import LogsView from './views/LogsView.vue';
import PartyView from './views/PartyView.vue';
import PlaylistEditView from './views/PlaylistEditView.vue';
import PlaylistsView from './views/PlaylistsView.vue';
import PlaylistView from './views/PlaylistView.vue';
import ProfileView from './views/ProfileView.vue';
import RadiosView from './views/RadiosView.vue';
import RadioView from './views/RadioView.vue';
import SettingsView from './views/SettingsView.vue';
import UserEditView from './views/UserEditView.vue';
import UsersView from './views/UsersView.vue';
import WorksView from './views/WorksView.vue';

//The library pages, one route each; the old ?view= of the front page went to these
const LIBRARY_VIEWS = ['songs', 'artists', 'albums', 'genres'];

//Hash history: the API will serve the built app as static files and needs no fallback route for deep links
//meta.permission: only for a user who has it, the others go to the library
//meta.section: the section of the LCD header the page belongs to, so its subviews light the same one
//meta.leftSide: the page has a left side (App draws the column, the page teleports its component into #left-side)
//meta.rightSide: false for a page that never opens a song: it takes the width of the right side too
const ROUTES = [
    {
        path: '/login',
        name: 'login',
        component: LoginView,
        meta: {
            isPublic: true
        }
    },
    //The party of a radio: whoever has the link listens, without a session. meta.isParty keeps the guard from asking
    //the API for one and App from drawing the header of the app
    {
        path: '/party/:token',
        name: 'party',
        component: PartyView,
        props: getTokenProps,
        meta: {
            isPublic: true,
            isParty: true
        }
    },
    {
        path: '/',
        redirect: redirectStartPage
    },
    {
        path: '/library/songs',
        name: 'library-songs',
        component: LibraryView,
        props: {
            mode: 'songs'
        },
        meta: {
            section: 'songs',
            leftSide: true
        }
    },
    {
        path: '/library/artists',
        name: 'library-artists',
        component: LibraryView,
        props: {
            mode: 'artists'
        },
        meta: {
            section: 'artists',
            leftSide: true
        }
    },
    {
        path: '/library/albums',
        name: 'library-albums',
        component: LibraryView,
        props: {
            mode: 'albums'
        },
        meta: {
            section: 'albums',
            leftSide: true
        }
    },
    {
        path: '/library/genres',
        name: 'library-genres',
        component: LibraryView,
        props: {
            mode: 'genres'
        },
        meta: {
            section: 'genres',
            leftSide: true
        }
    },
    //The groups: one artist, album or genre with its songs; groupKind says which view it is
    {
        path: '/library/artists/:id(\\d+)',
        name: 'library-artist',
        component: LibraryGroupView,
        props: getGroupProps,
        meta: {
            groupKind: 'artists',
            section: 'artists'
        }
    },
    {
        path: '/library/albums/:id(\\d+)',
        name: 'library-album',
        component: LibraryGroupView,
        props: getGroupProps,
        meta: {
            groupKind: 'albums',
            section: 'albums'
        }
    },
    {
        path: '/library/genres/:id(\\d+)',
        name: 'library-genre',
        component: LibraryGroupView,
        props: getGroupProps,
        meta: {
            groupKind: 'genres',
            section: 'genres'
        }
    },
    {
        path: '/playlists',
        name: 'playlists',
        component: PlaylistsView,
        meta: {
            section: 'playlists',
            leftSide: true
        }
    },
    {
        path: '/playlists/new',
        name: 'playlist-new',
        component: PlaylistEditView,
        meta: {
            section: 'playlists',
            permission: 'playlists.create'
        }
    },
    {
        path: '/playlists/:id(\\d+)',
        name: 'playlist',
        component: PlaylistView,
        props: getIdProps,
        meta: {
            section: 'playlists'
        }
    },
    {
        path: '/playlists/:id(\\d+)/edit',
        name: 'playlist-edit',
        component: PlaylistEditView,
        props: getIdProps,
        meta: {
            section: 'playlists'
        }
    },
    {
        path: '/radios',
        name: 'radios',
        component: RadiosView,
        meta: {
            section: 'radios'
        }
    },
    {
        path: '/radios/:id(\\d+)',
        name: 'radio',
        component: RadioView,
        props: getIdProps,
        meta: {
            section: 'radios'
        }
    },
    {
        path: '/add',
        name: 'add',
        component: AddView,
        meta: {
            section: 'add',
            permission: 'library.add',
            rightSide: false
        }
    },
    {
        path: '/profile',
        name: 'profile',
        component: ProfileView
    },
    {
        path: '/settings',
        name: 'settings',
        component: SettingsView,
        meta: {
            section: 'settings'
        },
        children: [
            {
                path: 'users',
                name: 'users',
                component: UsersView,
                meta: {
                    permission: 'users.manage'
                }
            },
            {
                path: 'users/new',
                name: 'user-new',
                component: UserEditView,
                meta: {
                    permission: 'users.manage'
                }
            },
            {
                path: 'users/:id(\\d+)/edit',
                name: 'user-edit',
                component: UserEditView,
                props: getIdProps,
                meta: {
                    permission: 'users.manage'
                }
            },
            {
                path: 'logs',
                name: 'logs',
                component: LogsView,
                meta: {
                    permission: 'users.manage'
                }
            },
            {
                path: 'duplicates',
                name: 'duplicates',
                component: DuplicatesView,
                meta: {
                    permission: 'library.view'
                }
            },
            {
                path: 'works',
                name: 'works',
                component: WorksView,
                meta: {
                    permission: 'users.manage'
                }
            }
        ]
    },
    //The users used to live at the top: the old paths go to the same pages under settings
    {
        path: '/users',
        redirect: {
            name: 'users'
        }
    },
    {
        path: '/users/new',
        redirect: {
            name: 'user-new'
        }
    },
    {
        path: '/users/:id(\\d+)/edit',
        redirect: redirectUserEdit
    },
    //The logs used to be a section of their own: the old path goes to the page under settings
    {
        path: '/logs',
        redirect: {
            name: 'logs'
        }
    }
];

export const router = createRouter({
    history: createWebHashHistory(),
    routes: ROUTES
});

router.beforeEach(checkSession);

function getIdProps(route) {
    return {
        id: Number(route.params.id)
    };
}

function getTokenProps(route) {
    return {
        token: route.params.token
    };
}

//The group pages take the kind from their route and the id from the path
function getGroupProps(route) {
    return {
        kind: route.meta.groupKind,
        groupId: Number(route.params.id)
    };
}

//An old user edit path goes to the same user under settings
function redirectUserEdit(route) {
    return {
        name: 'user-edit',
        params: {
            id: route.params.id
        }
    };
}

//The front page is the list of the radios; it used to be the library with ?view=, and each old view goes to its own page
function redirectStartPage(route) {
    if (LIBRARY_VIEWS.includes(route.query.view)) {
        return {
            name: 'library-' + route.query.view
        };
    }
    return {
        name: 'radios'
    };
}

async function checkSession(to) {
    //A party is for guests: it never asks who is logged in
    if (to.meta.isParty) {
        return true;
    }
    const auth = useAuthStore();
    if (!auth.isChecked) {
        await auth.loadUser();
    }
    if (to.meta.isPublic) {
        if (auth.user !== null && to.name === 'login') {
            return {
                name: 'radios'
            };
        }
        return true;
    }
    if (auth.user === null) {
        return {
            name: 'login'
        };
    }
    if (to.meta.permission !== undefined && !auth.can(to.meta.permission)) {
        return {
            name: 'library-songs'
        };
    }
    return true;
}
