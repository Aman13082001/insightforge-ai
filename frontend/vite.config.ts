import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, '..', ['VERCEL', 'VITE_'])
  if (command === 'build' && env.VERCEL === '1') {
    const endpoint = URL.parse(env.VITE_API_BASE_URL ?? '')
    if (!endpoint || endpoint.protocol !== 'https:' || !endpoint.hostname.endsWith('.onrender.com')
      || env.VITE_API_BASE_URL?.replace(/\/$/, '') !== endpoint.origin) {
      throw new Error('Set VITE_API_BASE_URL to the HTTPS origin of the Render service.')
    }
  }
  return {
    plugins: [react(), tailwindcss()],
    envDir: '..',
    server: {
      host: '127.0.0.1',
      strictPort: true,
      fs: {
        deny: ['.env', '.env.*', '*.{crt,pem,key}', '**/.git/**', '**/.retail-private/**', '**/.phase1-local/**',
          '**/.phase4-artifacts/**', '**/.phase5-artifacts/**', '**/.phase6-artifacts/**', '**/.phase7-artifacts/**',
          '**/.phase8-artifacts/**', '**/.phase9-artifacts/**'],
      },
      proxy: {
        '/api': 'http://127.0.0.1:8000',
      },
    },
  }
})
