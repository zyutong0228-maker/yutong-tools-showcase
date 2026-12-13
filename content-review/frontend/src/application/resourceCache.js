export class AsyncResourceCache {
  constructor({ now = () => Date.now() } = {}) {
    this.now = now
    this.entries = new Map()
  }

  peek(key) {
    const entry = this.entries.get(key)
    if (!entry || entry.status !== 'success' || entry.expiresAt <= this.now()) return null
    return entry
  }

  load(key, loader, { ttl = 30_000, tags = [], scope = {}, force = false, signal } = {}) {
    const existing = this.entries.get(key)
    if (!force && existing?.status === 'pending' && !existing.controller.signal.aborted) return this.subscribe(existing, signal)
    if (!force && existing?.status === 'success' && existing.expiresAt > this.now()) return Promise.resolve(existing.data)

    const controller = new AbortController()
    let promise
    try {
      promise = Promise.resolve(loader({ signal: controller.signal }))
    } catch (error) {
      promise = Promise.reject(error)
    }
    const entry = { status: 'pending', promise, controller, consumers: 0, tags: new Set(tags), scope }
    this.entries.set(key, entry)
    promise.then(data => {
      if (this.entries.get(key) !== entry || controller.signal.aborted) return
      entry.status = 'success'
      const resolvedTtl = typeof ttl === 'function' ? ttl(data) : ttl
      this.entries.set(key, {
        status: 'success', data, tags: new Set(tags), scope,
        updatedAt: this.now(), expiresAt: this.now() + resolvedTtl,
      })
    }).catch(error => {
      if (this.entries.get(key)?.promise === promise) this.entries.delete(key)
      return error
    })
    return this.subscribe(entry, signal)
  }

  subscribe(entry, signal) {
    entry.consumers += 1
    let settled = false
    const release = () => {
      if (settled) return
      settled = true
      entry.consumers = Math.max(0, entry.consumers - 1)
      queueMicrotask(() => {
        if (entry.status === 'pending' && entry.consumers === 0) entry.controller.abort()
      })
    }
    return new Promise((resolve, reject) => {
      const abort = () => {
        release()
        signal?.removeEventListener('abort', abort)
        entry.controller.signal.removeEventListener('abort', abort)
        const error = new Error('Request cancelled')
        error.name = 'AbortError'
        reject(error)
      }
      if (signal?.aborted) {
        abort()
        return
      }
      if (entry.controller.signal.aborted) { abort(); return }
      signal?.addEventListener('abort', abort, { once: true })
      entry.controller.signal.addEventListener('abort', abort, { once: true })
      entry.promise.then(value => {
        if (settled) return
        release()
        signal?.removeEventListener('abort', abort)
        entry.controller.signal.removeEventListener('abort', abort)
        resolve(value)
      }, error => {
        if (settled) return
        release()
        signal?.removeEventListener('abort', abort)
        entry.controller.signal.removeEventListener('abort', abort)
        reject(error)
      })
    })
  }

  invalidateTags(tags, scope = {}) {
    const tagSet = new Set(tags)
    for (const [key, entry] of this.entries) {
      const tagMatch = [...(entry.tags || [])].some(tag => tagSet.has(tag))
      const scopeMatch = Object.entries(scope).every(([field, value]) => (
        value == null || entry.scope?.[field] == null || String(entry.scope[field]) === String(value)
      ))
      if (tagMatch && scopeMatch) {
        entry.controller?.abort()
        this.entries.delete(key)
      }
    }
  }

  clear() {
    for (const entry of this.entries.values()) entry.controller?.abort()
    this.entries.clear()
  }
}

export const resourceCache = new AsyncResourceCache()
