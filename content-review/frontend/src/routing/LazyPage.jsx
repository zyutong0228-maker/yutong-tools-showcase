import { Component, Suspense, createElement, lazy } from 'react'

class PageLoadBoundary extends Component {
  state = { error: null }
  static getDerivedStateFromError(error) { return { error } }
  render() {
    if (!this.state.error) return this.props.children
    return <div className="app-loading" role="alert">
      <p>页面加载失败，请检查网络后重试。</p>
      <button className="btn btn-secondary" onClick={() => window.location.reload()}>重新加载页面</button>
    </div>
  }
}

// Browsers cache failed module imports. Recovery is an explicit user reload;
// the app's beforeunload guard protects any other unsaved source. Never auto-reload.
export function lazyPage(load) {
  const Page = lazy(load)
  return function LazyPage(props) {
    return createElement(PageLoadBoundary, null,
      createElement(Suspense, { fallback: <div className="app-loading" role="status">正在加载页面…</div> }, createElement(Page, props)))
  }
}
