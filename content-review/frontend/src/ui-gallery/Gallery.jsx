import { useState } from 'react'
import {
  Banner, Button, Checkbox, ChipToggleGroup, Dialog, Drawer, DropZone, EmptyState, Field, HelpPopover,
  MetricStrip, MoreMenu, Pagination, ProgressBar, Radio, SearchInput, SegmentedControl, Select, Skeleton,
  PageHeader, StatusDot, Tabs, TextArea, TextInput, ToastProvider, useToast,
} from '../components/ui/index.js'
import AccountSwitcher from '../components/shell/AccountSwitcher.jsx'
import '../components/shell/shell.css'
import './gallery.css'

const ACCOUNTS = [
  { value: 1, label: '数学陈老师', badge: 1 },
  { value: 2, label: '英语林老师', badge: 2 },
  { value: 3, label: '语文周老师', badge: 3 },
  { value: 4, label: '物理许老师', badge: 4 },
]
const NOTES = [
  { id: 1, title: '三年级应用题拆解', date: '11月7日', views: 449, ctr: '10.1%', saves: 6, status: ['good', '资料齐'] },
  { id: 2, title: '期末口算 20 天计划', date: '11月4日', views: 411, ctr: '8.8%', saves: 5, status: ['warn', '缺封面'] },
  { id: 3, title: '分数比大小一招搞定', date: '11月1日', views: 285, ctr: '9.3%', saves: 16, status: ['bad', '缺正文'] },
]

function Section({ id, title, note, children }) {
  return (
    <section className="g-section" id={id}>
      <h2>{title}{note && <small>{note}</small>}</h2>
      {children}
    </section>
  )
}

function Buttons() {
  const [busy, setBusy] = useState(false)
  const run = () => { setBusy(true); setTimeout(() => setBusy(false), 1500) }
  return (
    <div className="g-board g-grid g-buttons">
      <span className="g-cap" /><span className="g-cap">能点</span><span className="g-cap">不能点</span><span className="g-cap">处理中（点左边那个试试）</span>
      <span className="g-cap">主要</span><Button variant="primary" icon="weekly" onClick={run}>生成周报</Button><Button variant="primary" disabled>生成周报</Button><Button variant="primary" loading={busy} loadingText="生成中">生成周报</Button>
      <span className="g-cap">次要</span><Button icon="download">导出</Button><Button icon="download" disabled>导出</Button><Button loading loadingText="导出中">导出</Button>
      <span className="g-cap">文字</span><Button variant="text">报告历史</Button><Button variant="text" disabled>报告历史</Button><span />
      <span className="g-cap">危险</span><Button variant="danger">移除账号</Button><Button variant="danger" disabled>移除账号</Button><Button variant="danger" loading loadingText="移除中">移除账号</Button>
      <span className="g-cap">小号</span><Button variant="primary" size="sm">看板</Button><Button size="sm">导入</Button><Button variant="go">诊断</Button>
      <span className="g-cap">链接</span><a className="ui-link" href="#states">打开内容库 →</a><span /><span />
    </div>
  )
}

function Choices() {
  const [range, setRange] = useState('7d')
  const [metrics, setMetrics] = useState(['views', 'ctr'])
  const [grain, setGrain] = useState('note')
  const [tab, setTab] = useState('views')
  return (
    <div className="g-board g-pair">
      <div className="g-stack">
        <span className="g-cap">时间范围</span>
        <SegmentedControl label="时间范围" value={range} onChange={setRange} options={[{ value: '7d', label: '近 7 天' }, { value: '14d', label: '近 14 天' }, { value: 'all', label: '全部' }, { value: 'custom', label: '自定义' }]} />
        <span className="g-cap">图表指标（至少留一个）</span>
        <ChipToggleGroup label="图表指标" values={metrics} onChange={setMetrics} minSelected={1} options={[{ value: 'views', label: '观看' }, { value: 'ctr', label: '点击率' }, { value: 'eng', label: '互动' }]} />
        <span className="g-cap">粒度</span>
        <SegmentedControl label="粒度" value={grain} onChange={setGrain} options={[{ value: 'note', label: '逐篇' }, { value: 'week', label: '按周' }, { value: 'month', label: '按月' }]} />
      </div>
      <div className="g-stack">
        <span className="g-cap">页签（左右方向键也能切）</span>
        <Tabs label="排序" value={tab} onChange={setTab} tabs={[{ value: 'views', label: '按阅读' }, { value: 'ctr', label: '按点击率' }, { value: 'saves', label: '按收藏' }, { value: 'comments', label: '按评论' }]} />
        <p className="g-cap">当前：{tab}</p>
      </div>
    </div>
  )
}

function Forms() {
  const toast = useToast()
  const [name, setName] = useState('数学陈老')
  const [account, setAccount] = useState(1)
  const [mode, setMode] = useState('local')
  const [agree, setAgree] = useState(true)
  return (
    <div className="g-board">
      <div className="g-grid g-cols-4">
        <Field label="账号名称" hint="常态"><TextInput placeholder="例如：数学陈老师" /></Field>
        <Field label="账号名称" hint="最多 20 个字"><TextInput value={name} onChange={event => setName(event.target.value)} /></Field>
        <Field label="小红书号" error="小红书号不能有空格"><TextInput defaultValue="xhs 0001" /></Field>
        <Field label="账号名称" hint="不能改"><TextInput value="数学陈老师" disabled readOnly /></Field>
        <Field label="搜索"><SearchInput placeholder="搜索笔记标题" /></Field>
        <Field label="本期复盘（编辑报告时）" className="g-span-3"><TextArea defaultValue="先换标题再发一次，周三观察 48 小时观看。" /></Field>
      </div>
      <div className="g-grid g-cols-3 g-mt">
        <Field label="本次报告账号（点开能搜索）"><Select options={ACCOUNTS} value={account} onChange={setAccount} searchable searchPlaceholder="搜索账号" /></Field>
        <Field label="没选的时候"><Select options={ACCOUNTS} value={null} onChange={() => {}} placeholder="选择账号" /></Field>
        <div className="g-stack"><span className="g-cap">更多操作菜单</span>
          <MoreMenu items={[{ key: 'edit', label: '编辑账号', onSelect: () => toast('打开编辑') }, { key: 'import', label: '导入数据', onSelect: () => toast('去导入') }, { separator: true }, { key: 'remove', label: '移除账号', danger: true, onSelect: () => toast({ message: '已移除，可在空间设置恢复', tone: 'warn' }) }]} />
        </div>
      </div>
      <div className="g-grid g-cols-3 g-mt">
        <div className="g-stack"><span className="g-cap">勾选</span><Checkbox label="未选" /><Checkbox label="已选" checked={agree} onChange={event => setAgree(event.target.checked)} /><Checkbox label="不能选" disabled /></div>
        <div className="g-stack"><span className="g-cap">单选</span><Radio name="g-mode" label="本地版 · 免费" checked={mode === 'local'} onChange={() => setMode('local')} /><Radio name="g-mode" label="AI 版 · 可能产生费用" checked={mode === 'ai'} onChange={() => setMode('ai')} /></div>
        <div className="g-stack"><span className="g-cap">上传（把文件拖进来试试）</span><DropZone accept=".xlsx,.xls" title="拖入 Excel" note=".xlsx / .xls，最大 10MB" onFiles={files => toast(`收到 ${files[0].name}`)} /></div>
      </div>
    </div>
  )
}

function Data() {
  const [metric, setMetric] = useState('views')
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState(3)
  return (
    <>
      <MetricStrip
        selectedKey={metric}
        onSelect={setMetric}
        items={[
          { key: 'views', label: '观看量', value: '1,145', delta: '−14.8%', deltaDirection: 'down', note: '上周 1,344' },
          { key: 'rate', label: '互动率', value: '8.9%', delta: '−3.5 个点', deltaDirection: 'down', note: '上周 12.4%' },
          { key: 'ctr', label: '封面点击率', value: '9.4%', delta: '+0.5 个点', deltaDirection: 'up', note: '上周 8.9%' },
          { key: 'none', label: '封面点击率 · 没数据', empty: true, note: '本周 3 篇都没填曝光' },
        ]}
      />
      <div className="g-board g-mt g-flush">
        <div className="ui-table-wrap">
          <table className="ui-table">
            <thead><tr><th className="ui-table__main">笔记</th><th aria-sort="descending"><button type="button" className="ui-table__sort">阅读 ↓</button></th><th>点击率</th><th>收藏</th><th>状态</th><th className="ui-table__action"><span className="g-sr">操作</span></th></tr></thead>
            <tbody>
              {NOTES.map(note => (
                <tr key={note.id} aria-selected={note.id === selected} onClick={() => setSelected(note.id)}>
                  <td><span className="ui-table__title">{note.title}<small>{note.date}</small></span></td>
                  <td>{note.views}</td><td>{note.ctr}</td><td>{note.saves}</td>
                  <td><StatusDot tone={note.status[0]}>{note.status[1]}</StatusDot></td>
                  <td className="ui-table__action"><button type="button" className="ui-btn ui-btn--go">诊断<span className="ui-btn__arrow" aria-hidden="true">→</span></button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="g-tablefoot"><span className="g-cap">共 24 篇</span><Pagination page={page} pageCount={3} onChange={setPage} /></div>
      </div>
      <div className="g-board g-mt"><span className="g-cap">页数多的时候</span><Pagination page={10} pageCount={20} onChange={() => {}} /></div>
    </>
  )
}

function Feedback() {
  const toast = useToast()
  return (
    <div className="g-board g-stack">
      <div className="g-row">
        <Button onClick={() => toast('已复制到剪贴板')}>成功</Button>
        <Button onClick={() => toast({ message: '报告已保存', action: { label: '查看', onClick: () => toast({ message: '打开报告', tone: 'info' }) } })}>成功 + 操作</Button>
        <Button onClick={() => toast({ message: '请先选择账号', tone: 'warn' })}>提醒</Button>
        <Button onClick={() => toast({ message: '保存失败，请重试', tone: 'err', action: { label: '重试', onClick: () => toast('已保存') } })}>失败</Button>
        <span className="g-cap">点一下，顶部出现，3 秒后消失；连点同一个不会叠</span>
      </div>
      <Banner tone="err" title="AI 分析生成失败" actions={<Button size="sm">重新生成 AI</Button>}>本地报告已保存，可以继续查看和导出。原因：模型服务超时。</Banner>
      <Banner tone="warn" title="3 篇里只有 1 篇有正文" actions={<Button size="sm">去补正文</Button>}>AI 只能分析有正文的那篇，其余两篇只看数据。</Banner>
      <ProgressBar label="正在生成 AI 周报" />
      <ProgressBar value={60} label="导入进度" />
      <div className="g-row g-top">
        <div className="g-stack"><span className="g-cap">图表上悬停</span><div className="ui-tip"><div className="ui-tip__muted">11/01 分数比大小一招搞定</div>观看 <strong>285</strong>{'\u3000'}上周同位置 512</div></div>
        <div className="g-stack"><span className="g-cap">点问号出现的说明</span><span className="g-row">材料 M1 <HelpPopover title="材料 M1">有可靠正文，还缺可靠封面。AI 能分析正文，不分析封面。</HelpPopover></span></div>
      </div>
    </div>
  )
}

function Overlays() {
  const toast = useToast()
  const [open, setOpen] = useState('')
  const [busy, setBusy] = useState(false)
  const close = () => setOpen('')
  const startAi = () => { setBusy(true); setTimeout(() => { setBusy(false); close(); toast('已开始分析，可以关掉页面') }, 1200) }
  return (
    <div className="g-board g-row">
      <Button icon="sparkle" onClick={() => setOpen('ai')}>AI 深度洞察（要花钱的确认）</Button>
      <Button variant="danger" onClick={() => setOpen('remove')}>移除账号（危险确认）</Button>
      <Button onClick={() => setOpen('leave')}>离开没保存的页面</Button>
      <Button variant="primary" onClick={() => setOpen('drawer')}>新增账号（抽屉）</Button>
      <span className="g-cap">Esc 能关，关掉后焦点回到按钮</span>
      <Dialog open={open === 'ai'} onClose={close} busy={busy} title="生成 AI 深度洞察？" description="会调用模型，可能产生费用。"
        facts={[['分析范围', '数学陈老师 · 11月1日–11月7日'], ['用到的材料', '3 篇数据 · 1 篇正文']]}
        actions={<><Button onClick={close} disabled={busy}>取消</Button><Button variant="primary" loading={busy} loadingText="提交中" onClick={startAi} data-autofocus>开始分析</Button></>} />
      <Dialog open={open === 'remove'} onClose={close} title="移除“物理许老师”？" description="移除后可以在空间设置里恢复，已有报告不受影响。"
        actions={<><Button onClick={close} data-autofocus>取消</Button><Button variant="danger" onClick={() => { close(); toast({ message: '账号已移除，可在空间设置恢复', tone: 'warn' }) }}>移除</Button></>} />
      <Dialog open={open === 'leave'} onClose={close} closable={false} title="有没保存的修改" description="离开后，这次的修改会丢失。"
        actions={<><Button onClick={close} data-autofocus>继续编辑</Button><Button variant="danger" onClick={close}>离开</Button></>} />
      <Drawer open={open === 'drawer'} onClose={close} title="新增账号"
        footer={<><Button onClick={close}>取消</Button><Button variant="primary" onClick={() => { close(); toast('账号已保存') }}>保存</Button></>}>
        <Field label="账号名称"><TextInput placeholder="例如：数学陈老师" data-autofocus /></Field>
        <Field label="小红书号" hint="选填"><TextInput /></Field>
      </Drawer>
    </div>
  )
}

function States() {
  return (
    <div className="g-grid g-cols-3">
      <EmptyState kind="noAccount" title="还没有账号" description="先加一个小红书账号，才能导入数据" action={<Button variant="primary" size="sm">新增账号</Button>} />
      <EmptyState kind="noData" title="这个账号还没有数据" description="导入笔记数据后，这里会出现复盘" action={<Button variant="primary" size="sm">去导入数据</Button>} />
      <EmptyState kind="noResult" title="没找到“期中”相关的笔记" description="换个关键词，或者清空筛选" action={<Button size="sm">清空筛选</Button>} />
      <div className="g-board g-stack"><span className="g-cap">加载中（占位，不放转圈）</span><Skeleton width="60%" height={20} /><Skeleton width="90%" /><div className="g-row"><Skeleton height={54} /><Skeleton height={54} /><Skeleton height={54} /></div><Skeleton height={90} /></div>
      <EmptyState kind="error" title="数据没加载出来" description="后端服务没有响应，请确认已经运行 ./启动.command" action={<Button size="sm">重新加载</Button>} />
      <EmptyState kind="missing" title="找不到这份报告" description="链接可能已经失效，或报告已被删除" action={<Button size="sm">回到报告历史</Button>} />
    </div>
  )
}

const SHELL_ACCOUNTS = ['数学陈老师', '英语林老师', '语文王老师', '初二1班·物理周老师', '化学吴老师', '小升初规划·赵老师', '高考志愿填报指导·孙老师工作室'].map((name, index) => ({ id: index + 1, name }))

function SwitcherDemo({ caption, accounts, initial }) {
  const [selected, setSelected] = useState(initial)
  return (
    <div className="g-stack">
      <span className="g-cap">{caption}</span>
      <div className="g-shell-side"><AccountSwitcher accounts={accounts} selectedAccount={selected} onChange={setSelected} onAddAccount={() => {}} /></div>
    </div>
  )
}

function Shell() {
  return (
    <div className="g-stack">
      <div className="g-board g-stack">
        <PageHeader title="复盘看板" meta="11月1日 – 11月7日" actions={<><SegmentedControl label="时间范围" value="7d" onChange={() => {}} options={[{ value: '7d', label: '近 7 天' }, { value: '14d', label: '近 14 天' }, { value: 'all', label: '全部' }, { value: 'custom', label: '自定义' }]} /><Button variant="primary" icon="weekly">生成周报</Button></>} />
        <PageHeader title="内容库" meta="共 128 篇" actions={<SearchInput placeholder="搜索标题" aria-label="搜索标题" />} />
        <PageHeader title="矩阵账号" meta="7 个账号" actions={<Button variant="primary">新增账号</Button>} />
        <PageHeader title="数据导入" />
      </div>
      <div className="g-board g-grid g-shell-row">
        <SwitcherDemo caption="7 个账号：有搜索框" accounts={SHELL_ACCOUNTS} initial={1} />
        <SwitcherDemo caption="只有 1 个账号" accounts={SHELL_ACCOUNTS.slice(0, 1)} initial={1} />
        <SwitcherDemo caption="有账号但没选" accounts={SHELL_ACCOUNTS} initial={null} />
        <SwitcherDemo caption="没有账号" accounts={[]} initial={null} />
      </div>
    </div>
  )
}

export default function Gallery() {
  return (
    <ToastProvider>
      <main className="g-wrap">
        <h1>公共组件样板</h1>
        <p className="g-sub">真实组件，开发时对照 B1 预览检查用；不进正式构建。</p>
        <Section id="buttons" title="按钮"><Buttons /></Section>
        <Section id="choices" title="切换和页签"><Choices /></Section>
        <Section id="forms" title="输入和选择"><Forms /></Section>
        <Section id="data" title="指标和表格"><Data /></Section>
        <Section id="feedback" title="提示"><Feedback /></Section>
        <Section id="overlays" title="弹窗和抽屉"><Overlays /></Section>
        <Section id="states" title="没内容、加载中、出错"><States /></Section>
        <Section id="shell" title="页头和账号切换" note="B2：侧栏、手机菜单在正式页面里看"><Shell /></Section>
      </main>
    </ToastProvider>
  )
}
