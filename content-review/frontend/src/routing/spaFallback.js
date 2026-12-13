import { existsSync } from 'node:fs'
import path from 'node:path'

const BACKEND_PATH_PREFIXES = ['/api', '/health', '/download', '/downloads', '/files']

export function isBackendOwnedPath(pathname) {
  return BACKEND_PATH_PREFIXES.some(prefix => pathname === prefix || pathname.startsWith(`${prefix}/`))
}

export function backendPathBoundaryPlugin() {
  let config

  const isKnownStaticAsset = (pathname) => {
    if (!pathname.startsWith('/assets/')) return true
    const relativePath = pathname.slice(1)
    const candidates = [
      path.resolve(config.root, config.build.outDir, relativePath),
      path.resolve(config.publicDir, relativePath),
    ]
    return candidates.some(candidate => existsSync(candidate))
  }

  const protectBackendPaths = (server) => {
    server.middlewares.use((request, response, next) => {
      const pathname = new URL(request.url || '/', 'http://127.0.0.1').pathname
      const proxy = config.server?.proxy || {}
      if (Object.keys(proxy).some(prefix => pathname === prefix || pathname.startsWith(`${prefix}/`))) { next(); return }
      if (!isBackendOwnedPath(pathname) && isKnownStaticAsset(pathname)) {
        next()
        return
      }
      response.statusCode = 404
      response.setHeader('Content-Type', 'text/plain; charset=utf-8')
      response.end('Not found on frontend server')
    })
  }
  return {
    name: 'backend-path-boundary',
    configResolved(resolvedConfig) {
      config = resolvedConfig
    },
    configureServer: protectBackendPaths,
    configurePreviewServer: protectBackendPaths,
  }
}
