import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { ACCOUNT_SEARCH_MIN, findSelectedOption, groupAccountOptions, shouldShowAccountSearch, toAccountOptions } from './accountOptions.js'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')

test('accounts are numbered by list order starting from one', () => {
  const options = toAccountOptions([{ id: 9, name: '示例账号A' }, { id: 3, name: '示例账号B' }, { id: 5, name: '' }])
  assert.deepEqual(options.map(option => [option.value, option.badge]), [[9, 1], [3, 2], [5, 3]])
  assert.equal(options[2].label, '账号 3')
  assert.deepEqual(toAccountOptions(), [])
})

test('the search box appears from seven accounts on', () => {
  assert.equal(ACCOUNT_SEARCH_MIN, 7)
  assert.equal(shouldShowAccountSearch(0), false)
  assert.equal(shouldShowAccountSearch(1), false)
  assert.equal(shouldShowAccountSearch(6), false)
  assert.equal(shouldShowAccountSearch(7), true)
  assert.equal(shouldShowAccountSearch(30), true)
})

test('the selected option matches ids loosely and ignores missing or stale ids', () => {
  const options = toAccountOptions([{ id: 1, name: 'A' }, { id: 2, name: 'B' }])
  assert.equal(findSelectedOption(options, 2)?.label, 'B')
  assert.equal(findSelectedOption(options, '2')?.label, 'B')
  assert.equal(findSelectedOption(options, null), null)
  assert.equal(findSelectedOption(options, 99), null)
})

// 12 个账号：4 号名字里有“1”，10、11、12 号的序号以 1 开头但不等于 1
const TWELVE = toAccountOptions(
  ['示例账号甲', '示例账号乙', '示例账号丙', '示例账号1组·内容号', '示例账号戊', '示例账号己·内容策划',
    '示例账号庚·长文专栏与成长记录', '示例账号辛', '示例账号壬', '示例账号癸', '示例账号子', 'Art 美术课'].map((name, index) => ({ id: index + 101, name })),
)
const shape = groups => groups.map(group => [group.label, group.options.map(option => option.badge)])

test('a pure number puts the exact serial number first, then names containing it', () => {
  assert.deepEqual(shape(groupAccountOptions(TWELVE, '1')), [['序号 1', [1]], ['名字里有“1”', [4]]])
  assert.deepEqual(shape(groupAccountOptions(TWELVE, ' 1 ')), [['序号 1', [1]], ['名字里有“1”', [4]]])
})

test('serial numbers match exactly, not by prefix', () => {
  // 输入 1 不会把 10、11、12 号算进序号组
  const numbered = groupAccountOptions(TWELVE, '1').flatMap(group => group.options.map(option => option.badge))
  assert.ok(!numbered.includes(10) && !numbered.includes(11) && !numbered.includes(12))
  assert.deepEqual(shape(groupAccountOptions(TWELVE, '11')), [[null, [11]]])
})

test('only one group with results drops the heading', () => {
  assert.deepEqual(shape(groupAccountOptions(TWELVE, '7')), [[null, [7]]])
  assert.deepEqual(shape(groupAccountOptions(TWELVE, '示例账号')), [[null, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]]])
  assert.deepEqual(shape(groupAccountOptions(TWELVE, '99')), [])
  assert.deepEqual(shape(groupAccountOptions(TWELVE, '内容号')), [[null, [4]]])
})

test('an account shows up only once even when both its number and name match', () => {
  const options = toAccountOptions([{ id: 1, name: '1号账号' }, { id: 2, name: '小号1' }])
  assert.deepEqual(shape(groupAccountOptions(options, '1')), [['序号 1', [1]], ['名字里有“1”', [2]]])
})

test('text search ignores case and an empty query keeps the whole list ungrouped', () => {
  assert.deepEqual(shape(groupAccountOptions(TWELVE, 'art')), [[null, [12]]])
  assert.deepEqual(shape(groupAccountOptions(TWELVE, '')), [[null, TWELVE.map(option => option.badge)]])
  assert.deepEqual(shape(groupAccountOptions(TWELVE, '   ')), [[null, TWELVE.map(option => option.badge)]])
  assert.deepEqual(groupAccountOptions([], ''), [])
  assert.deepEqual(groupAccountOptions(), [])
})

test('the closed switcher shows only the name; numbers stay in the open list', () => {
  const source = read('./AccountSwitcher.jsx')
  const trigger = source.slice(source.indexOf('className="shell-account__trigger"'), source.indexOf('{open && ('))
  assert.doesNotMatch(trigger, /ui-badge-num|badge-empty/)
  assert.match(source, /role="option"[\s\S]*?ui-badge-num/)
  assert.match(source, /placeholder="搜索账号名或序号"/)
})

test('the switcher keeps clear-only-when-selected and links to accounts when there are none', () => {
  const source = read('./AccountSwitcher.jsx')
  assert.match(source, /\{selected && \([\s\S]*?清空当前账号/)
  assert.match(source, /options\.length === 0[\s\S]*?onAddAccount/)
  assert.match(source, /onChange\?\.\(null\)/)
})

test('the old phone navigation hacks are gone and the shell owns phone navigation', () => {
  const app = read('../../App.jsx')
  const matrixCss = read('../weekly/MatrixReportView.css')
  assert.doesNotMatch(app, /matrix-local-nav-toggle|matrixLocalNavOpen|data-matrix-nav-open/)
  assert.doesNotMatch(matrixCss, /matrix-local-nav-toggle|data-matrix-nav-open|\.sidebar-nav/)
  assert.match(app, /<MobileTopBar[\s\S]*?<NavDrawer/)
  // 页面样式（打印、手机内边距）依赖这几个类名，外壳必须保留
  for (const name of ['app-wrapper', 'sidebar', 'main-area', 'main-content']) {
    assert.match(app, new RegExp(`className="${name}[" ]`))
  }
})

test('the error screen does not hard-code a path from one computer', () => {
  const app = read('../../App.jsx')
  assert.doesNotMatch(app, /\/Users\//)
  assert.match(app, /启动\.command/)
})

test('phone rules are screen-only so printing never shows the top bar', () => {
  const css = read('./shell.css')
  assert.match(css, /@media screen and \(max-width: 900px\)/)
  assert.match(css, /@media print \{\s*\.shell-topbar, \.shell-drawer \{ display: none !important; \}/)
  assert.doesNotMatch(css, /@media \(max-width: 900px\)/)
})
