import { useEffect, useState } from 'react'

export default function BackToTop({ targetSelector = '.weekly-report-title' }) {
  const [visible, setVisible] = useState(false)

  useEffect(() => {
    const onScroll = () => setVisible(window.scrollY > 200)
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])

  const scrollToTop = () => {
    const el = document.querySelector(targetSelector)
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'start' })
    } else {
      window.scrollTo({ top: 0, behavior: 'smooth' })
    }
  }

  return (
    <button
      type="button"
      className={`weekly-back-to-top ui-btn ui-btn--secondary ui-btn--sm weekly-no-print ${visible ? 'visible' : ''}`}
      onClick={scrollToTop}
      aria-label="返回顶部"
    >
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <polyline points="18 15 12 9 6 15" />
      </svg>
      返回顶部
    </button>
  )
}
