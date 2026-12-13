import './ui.css'

/**
 * 页头：标题 + 一句灰色补充（日期、篇数、个数）+ 右侧操作。
 * 右侧最多一个黑色主按钮；手机上操作换到第二行。
 * 各页面在 B3–B7 改版时换上它。
 */
export default function PageHeader({ title, meta, actions }) {
  return (
    <header className="ui-page-header">
      <h1 className="ui-page-header__title">{title}</h1>
      {meta && <span className="ui-page-header__meta">{meta}</span>}
      {actions && <div className="ui-page-header__actions">{actions}</div>}
    </header>
  )
}
