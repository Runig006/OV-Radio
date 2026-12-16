import { fileURLToPath, URL } from 'node:url';
import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';

//While developing, uvicorn serves the API on this port and Vite the app
const API_URL = 'http://localhost:8000';

export default defineConfig({
    plugins: [vue()],
    css: {
        preprocessorOptions: {
            scss: {
                //The base SCSS taken from DMSc still uses @import
                silenceDeprecations: ['import', 'global-builtin', 'color-functions', 'color-opacity', 'if-function']
            }
        }
    },
    resolve: {
        alias: [
            //DMSc is vendored in src/dmsc (the npm package is in a private registry)
            { find: '~doubledot/dmsc', replacement: fileURLToPath(new URL('./src/dmsc', import.meta.url)) },
            { find: '@doubledot/dmsc', replacement: fileURLToPath(new URL('./src/dmsc', import.meta.url)) },
            { find: '@', replacement: fileURLToPath(new URL('./src', import.meta.url)) }
        ]
    },
    server: {
        proxy: {
            //The front keeps /api in its own paths; the backend has no such prefix, so it is rewritten away
            '/api': {
                target: API_URL,
                ws: true,
                rewrite: (path) => path.replace(/^\/api/, '')
            }
        }
    }
});
