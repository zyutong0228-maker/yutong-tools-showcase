// 账号切换用到的纯函数（便于测试）

/** 账号数量达到这个数才显示搜索框（用户 2026-11-10 定：7 个起，大约是列表开始需要滑动的时候） */
export const ACCOUNT_SEARCH_MIN = 7

export function shouldShowAccountSearch(count) {
  return Number(count) >= ACCOUNT_SEARCH_MIN
}

/** 把账号列表变成下拉选项；序号就是账号在列表里的顺序，从 1 开始。 */
export function toAccountOptions(accounts = []) {
  return accounts.map((account, index) => ({
    value: account.id,
    label: account.name || `账号 ${index + 1}`,
    badge: index + 1,
  }))
}

/**
 * 搜索账号，结果分组（用户 2026-11-10 定）：
 * - 输入纯数字时，序号正好等于它的账号单独一组放最前（“序号 1”）；输入 1 不会把 10、11 号算进来；
 * - 名字里含这串字的账号另成一组（“名字里有“1””），不区分大小写；
 * - 同一个账号只出现一次；只有一组有结果时不加小标题；没输入时整份列表一组、无小标题。
 * 返回 [{ key, label, options }]，没有结果返回空数组。
 */
export function groupAccountOptions(options = [], query = '') {
  const needle = String(query || '').trim()
  if (!needle) return options.length ? [{ key: 'all', label: null, options }] : []
  const byNumber = /^\d+$/.test(needle) ? options.filter(option => option.badge === Number(needle)) : []
  const lower = needle.toLowerCase()
  const byName = options.filter(option => !byNumber.includes(option) && String(option.label).toLowerCase().includes(lower))
  const groups = []
  if (byNumber.length) groups.push({ key: 'number', label: `序号 ${Number(needle)}`, options: byNumber })
  if (byName.length) groups.push({ key: 'name', label: `名字里有“${needle}”`, options: byName })
  if (groups.length === 1) groups[0].label = null
  return groups
}

/** 当前选中的那一项；没选或已失效返回 null。 */
export function findSelectedOption(options, selectedId) {
  if (selectedId == null) return null
  return options.find(option => String(option.value) === String(selectedId)) || null
}
