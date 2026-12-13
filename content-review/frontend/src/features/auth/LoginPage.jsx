import { useState, useEffect } from 'react'
import { apiLogin, apiRequest } from '../../api'

function LoginPage({ serverError, phase3 = false, setupRequired = false }) {
  const [username, setUsername] = useState('owner')
  const [bootstrapToken, setBootstrapToken] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState(serverError || '')
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    if (serverError) {
      setError(serverError)
    }
  }, [serverError])

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    if (!password.trim()) {
      setError('请输入密码')
      return
    }
    setLoading(true)
    try {
      if (setupRequired) {
        await apiRequest('/api/auth/setup', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username, password, bootstrap_token: bootstrapToken }) })
      }
      await apiLogin(phase3 ? password : password.trim(), phase3 ? username : undefined)
      window.location.reload()
    } catch (err) {
      setError(err.message || '登录失败')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="login-page">
      <div className="login-card">
        <div className="login-brand">
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#006aff" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
            <line x1="18" y1="20" x2="18" y2="10" />
            <line x1="12" y1="20" x2="12" y2="4" />
            <line x1="6" y1="20" x2="6" y2="14" />
          </svg>
          <h1>复盘神器</h1>
        </div>
        <p className="login-hint">{setupRequired ? '设置你的管理员密码（至少8个字符）' : phase3 ? '登录你的独立空间' : '请输入访问密码'}</p>
        <form onSubmit={handleSubmit}>
          {phase3 && <input className="login-input" aria-label="用户名" autoComplete="username" value={username} onChange={e => setUsername(e.target.value)} required />}
          {setupRequired && <label>选择本机初始化文件
            <input type="file" accept=".json" onChange={async e => {
              try { const value = JSON.parse(await e.target.files[0].text()); setBootstrapToken(value.bootstrap_token || ''); setError('') }
              catch { setBootstrapToken(''); setError('初始化文件无效') }
            }} required />
          </label>}
          <input
            type="password"
            className="login-input"
            placeholder="密码"
            aria-label="密码"
            autoComplete={setupRequired ? "new-password" : "current-password"}
            minLength={setupRequired ? 8 : undefined}
            value={password}
            onChange={e => setPassword(e.target.value)}
            autoFocus
          />
          {error && <p className="login-error">{error}</p>}
          <button type="submit" className="login-btn" disabled={loading}>
            {loading ? '处理中...' : setupRequired ? '设置密码并进入' : '进入'}
          </button>
        </form>
      </div>
    </div>
  )
}

export default LoginPage
