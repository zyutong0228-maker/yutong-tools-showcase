// 下拉、菜单、页签共用的键盘移动规则（纯函数，便于测试）

/** 找下一个可选项的位置；遇到不可用的项会跳过，首尾相连。找不到返回 -1。 */
export function nextEnabledIndex(items, current, step) {
  const count = items.length
  if (!count || !step) return -1
  let index = current
  for (let tried = 0; tried < count; tried += 1) {
    index = ((index + step) % count + count) % count
    if (!items[index]?.disabled) return index
  }
  return -1
}

/** 第一个或最后一个可选项。 */
export function edgeEnabledIndex(items, fromEnd = false) {
  return nextEnabledIndex(items, fromEnd ? 0 : -1, fromEnd ? -1 : 1)
}

/** 把按键翻译成新的位置；不认识的按键返回 null。 */
export function indexForKey(items, current, key, { horizontal = false } = {}) {
  const prev = horizontal ? 'ArrowLeft' : 'ArrowUp'
  const next = horizontal ? 'ArrowRight' : 'ArrowDown'
  if (key === next) return nextEnabledIndex(items, current < 0 ? -1 : current, 1)
  if (key === prev) return nextEnabledIndex(items, current < 0 ? 0 : current, -1)
  if (key === 'Home') return edgeEnabledIndex(items)
  if (key === 'End') return edgeEnabledIndex(items, true)
  return null
}

/** 按关键字过滤（不区分大小写，去掉首尾空格）。 */
export function filterByQuery(items, query, getText = item => item.label) {
  const needle = String(query || '').trim().toLowerCase()
  if (!needle) return items
  return items.filter(item => String(getText(item) ?? '').toLowerCase().includes(needle))
}
