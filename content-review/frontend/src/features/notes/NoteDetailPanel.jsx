import _MaterialLevelHelp from '../../components/MaterialLevelHelp.jsx'
import { isPhase3 } from '../../api'
import { useState } from 'react'
import { Button } from '../../components/ui'
import { formatCoverClickRate } from '../../utils/noteMetrics'
import { buildNoteDetailAnalysis } from '../../utils/noteDetailAnalysis.js'

export default function NoteDetailPanel({ note, onDelete, setPage, getNoteTags, getEngagement, parseNoteContentSections, formatPublishTime, formatNum }) {
  const tags = getNoteTags(note.id)
  const engagement = getEngagement(note)
  const detailAnalysis = buildNoteDetailAnalysis(note, { performanceTags: tags })
  const judgment = detailAnalysis.dataJudgement
  const structures = detailAnalysis.bodyObservations
  const actions = detailAnalysis.actions
  const parsed = parseNoteContentSections(note.content)
  const sourceBodyImages = Array.isArray(note.material_source_evidence?.body_image_urls)
    ? note.material_source_evidence.body_image_urls.filter(Boolean)
    : []
  const materialImageLinks = [
    ...(note.cover_url ? [{ label: '封面', url: note.cover_url }] : []),
    ...sourceBodyImages.map((url, index) => ({ label: `正文图片 ${index + 2}`, url })),
    ...parsed.imageUrls.map((url, index) => ({ label: `内容图片 ${index + 1}`, url })),
  ].filter((item, index, items) => items.findIndex(candidate => candidate.url === item.url) === index)
  const [showRawContent, setShowRawContent] = useState(false)

  const [copyReuseLabel, setCopyReuseLabel] = useState('复制正文观察')
  const [copyFullLabel, setCopyFullLabel] = useState('复制完整正文')
  const [copyOcrLabel, setCopyOcrLabel] = useState('复制OCR正文')
  const [copyDescLabel, setCopyDescLabel] = useState('复制页面描述')

  const doCopy = async (text, setLabel, defaultLabel) => {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text)
      } else {
        const ta = document.createElement('textarea')
        ta.value = text
        document.body.appendChild(ta)
        ta.select()
        document.execCommand('copy')
        document.body.removeChild(ta)
      }
      setLabel('已复制')
    } catch {
      setLabel('复制失败')
    }
    setTimeout(() => setLabel(defaultLabel), 2000)
  }

  const handleCopyReuse = () => doCopy(structures.join('\n'), setCopyReuseLabel, '复制正文观察')
  const handleCopyFull = () => doCopy(parsed.plainContent || note.content || '', setCopyFullLabel, '复制完整正文')
  const handleCopyOcr = () => doCopy(parsed.bodyOcr, setCopyOcrLabel, '复制OCR正文')
  const handleCopyDesc = () => doCopy(parsed.pageDescription, setCopyDescLabel, '复制页面描述')

  const hasAnyContent = parsed.pageDescription || parsed.hashtags || parsed.coverOcr || parsed.bodyOcr || parsed.plainContent
  const sourceLabel = parsed.bodyOcr ? '正文图片 OCR' : (parsed.pageDescription ? '页面描述' : (parsed.plainContent ? '普通正文' : '无'))

  return (
    <div className="notes-detail">
      <p className="notes-detail__meta">{note.account_name} · {formatPublishTime(note)}</p>

      <section className="notes-detail__section">
        <h3 className="notes-detail__heading">数据表现</h3>
        <div className="notes-detail__metrics">
          <div className="notes-detail__metric"><span>阅读</span><strong>{formatNum(note.views, note, 'views')}</strong></div>
          <div className="notes-detail__metric"><span>点赞</span><strong>{formatNum(note.likes, note, 'likes')}</strong></div>
          <div className="notes-detail__metric"><span>收藏</span><strong>{formatNum(note.saves, note, 'saves')}</strong></div>
          <div className="notes-detail__metric"><span>评论</span><strong>{formatNum(note.comments, note, 'comments')}</strong></div>
          <div className="notes-detail__metric"><span>互动率</span><strong>{engagement}</strong></div>
          <div className="notes-detail__metric"><span>封面点击</span><strong>{formatCoverClickRate(note)}</strong></div>
        </div>
      </section>

      <section className="notes-detail__section">
        <h3 className="notes-detail__heading">正文内容</h3>
        {hasAnyContent ? (
          <>
            <div className="notes-detail__content-meta">
              <span>类型：{parsed.contentType}</span>
              <span>完整度：{parsed.completeness}</span>
              <span>图片：{materialImageLinks.length} 张</span>
              <span>来源：{sourceLabel}</span>
            </div>

            {parsed.hashtags && (
              <div className="notes-detail__sub-block">
                <h4 className="notes-detail__sub-heading">话题标签</h4>
                <div className="notes-detail__tags">
                  {parsed.hashtags.split(/\s+/).filter(h => h.startsWith('#')).map((h, i) => (
                    <span key={i} className="notes-detail__tag">{h}</span>
                  ))}
                </div>
              </div>
            )}

            {parsed.contentType === '纯标签' && !parsed.pageDescription && !parsed.bodyOcr && (
              <p className="notes-detail__warn">仅检测到话题标签，正文可能不完整</p>
            )}

            {parsed.pageDescription && (
              <div className="notes-detail__sub-block">
                <h4 className="notes-detail__sub-heading">页面描述</h4>
                <div className="notes-detail__text-scroll">
                  <p className="notes-detail__text">{parsed.pageDescription}</p>
                </div>
              </div>
            )}

            {parsed.bodyOcr && (
              <div className="notes-detail__sub-block">
                <h4 className="notes-detail__sub-heading">正文图片 OCR</h4>
                <div className="notes-detail__ocr">
                  <div className="notes-detail__text-scroll">
                    <p className="notes-detail__text">{parsed.bodyOcr}</p>
                  </div>
                </div>
              </div>
            )}

            {parsed.coverOcr && (
              <div className="notes-detail__sub-block">
                <h4 className="notes-detail__sub-heading">封面 OCR</h4>
                <div className="notes-detail__text-scroll">
                  <p className="notes-detail__text">{parsed.coverOcr}</p>
                </div>
              </div>
            )}

            {parsed.collectStatus && (
              <div className="notes-detail__sub-block">
                <h4 className="notes-detail__sub-heading">采集状态</h4>
                <p className="notes-detail__text notes-detail__text--small">{parsed.collectStatus}</p>
              </div>
            )}

            {materialImageLinks.length > 0 && (
              <div className="notes-detail__sub-block">
                <h4 className="notes-detail__sub-heading">图片链接</h4>
                <div className="notes-detail__links">
                  {materialImageLinks.slice(0, 3).map((item, i) => (
                    <a key={i} href={item.url} target="_blank" rel="noreferrer" className="ui-link notes-detail__link">
                      {item.label}：{item.url}
                    </a>
                  ))}
                  {materialImageLinks.length > 3 && (
                    <span className="notes-detail__links-more">共 {materialImageLinks.length} 张图片链接</span>
                  )}
                </div>
              </div>
            )}

            {!parsed.hasStructuredSections && parsed.plainContent && (
              <div className="notes-detail__sub-block">
                <div className="notes-detail__text-scroll">
                  <p className="notes-detail__text">{parsed.plainContent}</p>
                </div>
              </div>
            )}

            {parsed.hasStructuredSections && (
              <div className="notes-detail__raw-toggle">
                <button
                  type="button"
                  className="ui-link"
                  onClick={() => setShowRawContent(v => !v)}
                >
                  {showRawContent ? '收起原文' : '查看原文'}
                </button>
                {showRawContent && (
                  <div className="notes-detail__raw">
                    <pre className="notes-detail__pre">{parsed.plainContent}</pre>
                  </div>
                )}
              </div>
            )}
          </>
        ) : (
          <p className="notes-detail__empty">暂无正文内容</p>
        )}
      </section>

      <section className="notes-detail__section notes-detail__judgment">
        <h3 className="notes-detail__heading">数据判定</h3>
        <p className="notes-detail__text">{judgment}</p>
        {tags.length > 0 && (
          <div className="notes-detail__labels">
            {tags.map(t => (
              <span key={t.key} className="notes-detail__label">{t.label}</span>
            ))}
          </div>
        )}
      </section>

      <section className="notes-detail__section">
        <h3 className="notes-detail__heading">材料状态</h3>
        <p className="notes-detail__text notes-detail__material-line">
          <_MaterialLevelHelp>{detailAnalysis.materialLabel}</_MaterialLevelHelp>
        </p>
        <p className="notes-detail__text">当前可以分析：{detailAnalysis.currentAnalysis.join('、')}</p>
        {detailAnalysis.blockedAnalysis.length > 0 && (
          <p className="notes-detail__text">暂不可分析：{detailAnalysis.blockedAnalysis.join('、')}</p>
        )}
      </section>

      <section className="notes-detail__section">
        <h3 className="notes-detail__heading">标题观察</h3>
        <ul className="notes-detail__list">
          {detailAnalysis.titleObservations.map((item, index) => <li key={index}>{item}</li>)}
        </ul>
      </section>

      {structures.length > 0 && (
        <section className="notes-detail__section">
          <h3 className="notes-detail__heading">正文观察</h3>
          <ul className="notes-detail__list">
            {structures.map((item, index) => <li key={index}>{item}</li>)}
          </ul>
        </section>
      )}

      <section className="notes-detail__section">
        <h3 className="notes-detail__heading">建议动作</h3>
        <ul className="notes-detail__list">
          {actions.map((a, i) => <li key={i}>{a}</li>)}
        </ul>
      </section>

      <div className="notes-detail__actions">
        {structures.length > 0 && (
          <Button variant="secondary" size="sm" onClick={handleCopyReuse}>{copyReuseLabel}</Button>
        )}
        {(parsed.plainContent || note.content) && (
          <Button variant="secondary" size="sm" onClick={handleCopyFull}>{copyFullLabel}</Button>
        )}
        {parsed.bodyOcr && (
          <Button variant="secondary" size="sm" onClick={handleCopyOcr}>{copyOcrLabel}</Button>
        )}
        {parsed.pageDescription && (
          <Button variant="secondary" size="sm" onClick={handleCopyDesc}>{copyDescLabel}</Button>
        )}
      </div>

      <div className="notes-detail__footer">
        <button type="button" className="notes-detail__danger" onClick={() => onDelete(note)}>
          {isPhase3() ? '移除本篇' : '删除本篇'}
        </button>
        <Button variant="primary" onClick={() => setPage?.('analysis', { accountId: note.account_id, noteId: note.id })}>诊断这篇 →</Button>
      </div>
    </div>
  )
}
