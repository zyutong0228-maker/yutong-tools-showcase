import { useState } from 'react'
import { getSpaceSettings, sendSpaceCommand as send } from '../../application/services.js'
import { createRequestKey } from '../../application/requestKey.js'
import { useAsyncResource } from '../../application/useAsyncResource.js'


export default function SpaceSettings({ user, onClose, onRestored }) {
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [oldPassword, setOldPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [resetUser, setResetUser] = useState('')
  const [resetPassword, setResetPassword] = useState('')
  const resource = useAsyncResource(createRequestKey('space', { isAdmin: user?.is_admin }),
    options => getSpaceSettings(user?.is_admin, options))
  const removed = resource.data?.removed || []
  const users = resource.data?.users || []
  const load = resource.reload
  const run = async operation => {
    setBusy(true); setError(''); setMessage('')
    try { await operation(); await load() }
    catch (e) { setError(e.technicalMessage || e.message) }
    finally { setBusy(false) }
  }
  return <div className="space-settings-backdrop">
    <section className="space-settings" role="dialog" aria-modal="true" aria-labelledby="space-title">
      <header><h2 id="space-title">空间设置</h2><button onClick={onClose} aria-label="关闭空间设置">关闭</button></header>
      <p>当前用户：{user?.login_name}。每位用户的数据保存在自己的空间。</p>
      {(error || resource.error) && <p role="alert" className="login-error">{error || resource.error.userMessage || resource.error.message}</p>}
      {message && <p role="status">{message}</p>}
      <h3>修改密码</h3>
      <form onSubmit={e => { e.preventDefault(); run(async () => {
        await send('/api/auth/password', 'POST', { old_password: oldPassword, new_password: newPassword }); window.location.reload()
      }) }}>
        <input aria-label="当前密码" placeholder="当前密码" type="password" autoComplete="current-password" value={oldPassword} onChange={e => setOldPassword(e.target.value)} required />
        <input aria-label="新密码" placeholder="新密码，至少8个字符" type="password" autoComplete="new-password" minLength={8} value={newPassword} onChange={e => setNewPassword(e.target.value)} required />
        <button disabled={busy}>修改并重新登录</button>
      </form>
      <h3>已移除的账号与笔记</h3>
      {removed.length === 0 && <p>暂无已移除项目。</p>}
      <ul>{removed.map(item => <li key={`${item.entity_type}:${item.entity_id}`}>
        <span>{item.entity_type === 'account' ? '账号' : '笔记'} · {item.label}</span>
        <button disabled={busy} onClick={() => run(async () => { await send(`/api/removed/${item.entity_type}/${item.entity_id}/restore`, 'POST', {}); onRestored() })}>恢复</button>
      </li>)}</ul>
      {user?.is_admin === 1 && <>
        <h3>登录用户</h3>
        <form onSubmit={e => { e.preventDefault(); run(async () => {
          await send('/api/auth/users', 'POST', { username, password }); setUsername(''); setPassword(''); setMessage('已创建独立空间')
        }) }}>
          <input aria-label="新用户名" placeholder="用户名（字母、数字、下划线）" autoComplete="off" value={username} onChange={e => setUsername(e.target.value)} required />
          <input aria-label="初始密码" placeholder="初始密码，至少8个字符" type="password" autoComplete="new-password" minLength={8} value={password} onChange={e => setPassword(e.target.value)} required />
          <button disabled={busy}>创建用户</button>
        </form>
        <ul>{users.map(item => <li key={item.user_id}><span>{item.login_name} · {item.enabled ? '可登录' : '已停用'}</span>
          {item.user_id !== user.user_id && <button disabled={busy} onClick={() => run(() => send(`/api/auth/users/${item.user_id}`, 'PATCH', { enabled: !item.enabled }))}>{item.enabled ? '停用' : '启用'}</button>}
          <button disabled={busy} onClick={() => { setResetUser(item.user_id); setResetPassword('') }}>重置密码</button>
        </li>)}</ul>
        {resetUser && <form onSubmit={e => { e.preventDefault(); run(async () => {
          await send(`/api/auth/users/${resetUser}/password`, 'POST', { new_password: resetPassword }); setResetUser(''); setResetPassword(''); setMessage('密码已重置，该用户的旧登录已失效')
        }) }}>
          <label>为 {users.find(item => item.user_id === resetUser)?.login_name} 设置新密码<input aria-label="重置密码" type="password" autoComplete="new-password" minLength={8} value={resetPassword} onChange={e => setResetPassword(e.target.value)} required /></label>
          <button disabled={busy}>保存新密码</button><button type="button" onClick={() => setResetUser('')}>取消</button>
        </form>}
      </>}
    </section>
  </div>
}
