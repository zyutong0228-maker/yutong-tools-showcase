// 页码窗口（纯函数）
/** 页码：最多显示 7 个位置，中间用省略号。 */
export function pageWindow(page, pageCount) {
  if (pageCount <= 7) return Array.from({ length: pageCount }, (_, index) => index + 1)
  const pages = new Set([1, pageCount, page - 1, page, page + 1])
  if (page <= 3) [2, 3, 4].forEach(item => pages.add(item))
  if (page >= pageCount - 2) [pageCount - 3, pageCount - 2, pageCount - 1].forEach(item => pages.add(item))
  const sorted = [...pages].filter(item => item >= 1 && item <= pageCount).sort((a, b) => a - b)
  return sorted.flatMap((item, index) => (index > 0 && item - sorted[index - 1] > 1 ? ['gap', item] : [item]))
}
