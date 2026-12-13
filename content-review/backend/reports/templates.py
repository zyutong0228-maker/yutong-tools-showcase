"""Legacy-compatible local text and full-article Markdown (no AI calls)."""
import math
import re
from business_rules import engagement_rate as raw_engagement_rate, interaction_count
from material_evidence import evaluate_material_evidence, parse_content_sections
from reports.facts import classify, cover_click_rate, material_summary, round_number


def engagement_rate(note, decimals=1):
    value = raw_engagement_rate(note)
    return round_number(value, decimals) if value is not None else None


def whole(value):
    return f'{math.floor(value + .5):,}'


def metric(value):
    return '暂无数据' if value is None or value == '' else f'{float(value):g}'


def paragraphs(text):
    if '\n\n' in text:
        return re.sub(r'\n+', '\n\n', text).strip()
    sentences = [s.strip() for s in re.findall(r'[^。！？；]+[。！？；]?', text) if s.strip()]
    chunks = []
    while sentences:
        chunk = sentences.pop(0)
        if sentences and len(chunk) + len(sentences[0]) < 120:
            chunk += sentences.pop(0)
        chunks.append(chunk)
    return '\n\n'.join(chunks)


def note_analysis(note, average_views=0, average_engagement=None, is_top=False, is_candidate=True):
    m = evaluate_material_evidence(note)
    views, likes, saves, comments = [metric(note.get(k)) for k in ('views', 'likes', 'saves', 'comments')]
    eng = engagement_rate(note, 1)
    rank = '本篇按阅读数进入当前周期 TOP 内容。' if is_top else '本篇进入当前周期候选问题内容集合。' if is_candidate else '本篇属于当前周期内容。'
    data = f'已证实事实：阅读 {views}，点赞 {likes}，收藏 {saves}，评论 {comments}，互动率 {"暂无数据" if eng is None else f"{eng:.1f}%"}。'
    if average_views > 0 and note.get('views') is not None:
        data += f'账号平均阅读 {math.floor(average_views+.5)}。'
    if average_engagement is not None:
        data += f'账号加权互动率 {average_engagement:.1f}%。'
    title = str(note.get('title') or '').strip()
    # JS String.length counts UTF-16 code units.
    features = [f'标题共 {len(title.encode("utf-16-le"))//2} 字']
    if re.search(r'[0-9]', title): features.append('包含数字')
    if re.search(r'[?？]', title): features.append('使用问句')
    if not title: features.append('缺少标题文本')
    gaps = ([] if m['hasEffectiveBody'] else ['可靠正文']) + ([] if m['hasReliableCover'] else ['可靠封面']) + (['完整正文图片 OCR'] if m['materialLevel'] == 'M3' else [])
    boundary = f'材料不足：当前缺少{"、".join(gaps)}。' if gaps else '材料状态：正文、可靠封面和正文图片 OCR 证据完整。' if m['materialLevel'] == 'M4' else '材料状态：可靠正文和可靠封面证据已确认。'
    content = f'已证实事实：{rank}{"，".join(features)}。{boundary}'
    if m['materialLevel'] == 'M3':
        content += ' OCR 状态：正文图片已经获得，OCR 尚未完整完成，正文结构保持关闭。'
    elif m['hasEffectiveBody']:
        body = parse_content_sections(note.get('content'))['effectiveBodyText'].strip()
        count = len([s for s in re.split(r'\n\s*\n|\r?\n', body) if s.strip()])
        cta = '检测到行动引导文本' if re.search(r'评论区|留言|私信|关注|收藏|点赞|你会|你家|告诉我', body) else '未检测到明确行动引导文本'
        content += f' 正文观察：已读取可靠正文，共 {len(body.encode("utf-16-le"))//2} 字，{count} 个非空段落；{cta}。'
    content += ' '+('封面材料：已确认可靠封面材料；本地规则未读取图片像素，因此不生成颜色、排版和主体结论。' if m['hasReliableCover'] else '封面材料：缺少可靠封面，视觉结论保持关闭。')+' 待验证假设：标题文本方向可以作为后续测试候选，需通过新内容数据验证。'
    follow = '待验证方向：先完成正文图片 OCR，再基于完整材料生成新分析。' if m['materialLevel'] == 'M3' else f'待验证方向：保留标题文本候选，{"基于原文逐项核对主题、段落和行动引导" if m["hasEffectiveBody"] else "补充可靠正文"}，{"另行读取图片像素后检查视觉" if m["hasReliableCover"] else "补充并确认可靠封面"}。'
    problem = f'已证实事实：{rank}{data.removeprefix("已证实事实：")} {boundary} 待验证假设：当前指标差异可能对应多个原因，标题、正文和视觉原因均需独立验证。'
    suggestion = f'待验证方向：先记录标题文本特征和指标差异；{"正文观察只引用已读取原文" if m["hasEffectiveBody"] else "补充可靠正文后再检查内容维度"}；{"视觉观察需要实际读取图片像素" if m["hasReliableCover"] else "补充可靠封面证据后再检查视觉维度"}。'
    return dict(materialEvidence=m, tags=(['TOP 内容'] if is_top else ['候选问题内容'] if is_candidate else [])+[f'材料 {m["materialLevel"]}'],
                dataAnalysis=data, contentAnalysis=content, followUp=follow, problemAnalysis=problem, suggestion=suggestion,
                rewrite=f'标题候选：围绕《{note.get("title") or "当前标题"}》保留原主题，只测试一个可识别的文本变量，并用新内容数据验证。')


def build_report(notes, settings, label):
    count = len(notes)
    if not count:
        return dict(conclusion=f'{label} 暂无有效发布日期范围内的笔记，请调整时间范围或补充发布日期。',
                    keyData=dict(summary=f'{label} 暂无可纳入统计的笔记。', pills=[]), allNotes=[], topNotes=[], problemNotes=[],
                    nextActions=[dict(direction=d, description=s, example='') for d,s in [
                        ('检查发布日期','确认笔记是否包含真实发布日期，缺少发布日期的笔记不会进入当前统计范围。'),
                        ('调整时间范围','切换到近一月或自定义日期，查看是否有可纳入统计的内容。'),
                        ('重新生成','调整后重新生成周报。')]] if settings['includeActions'] else [])
    views = sum(n.get('views') or 0 for n in notes)
    saves = sum(n.get('saves') or 0 for n in notes)
    avg = math.floor(views/count+.5)
    top, problem, rules = classify(notes)
    eng, ccr = rules['metrics']['engagement_rate'], cover_click_rate(notes)
    eng_text = '暂无数据' if eng is None else f'{eng:.1f}%'
    m = material_summary(notes)
    conclusion = f'{count} 篇笔记，平均阅读 {avg}，互动率 {eng_text}。'+('先记录领先内容，再检查候选问题内容的材料与观察时长。' if count>=3 and eng is not None else '当前样本较少，先补充材料，暂不判断趋势。')
    summary = f'{label} 共发布 {count} 篇笔记，观看量 {whole(views)}，互动率 {eng_text}，收藏 {whole(saves)}。'
    summary += '\n\n'+(f'封面点击率 {ccr:g}%，该值只作为指标事实。' if ccr is not None else '封面点击率样本不足，不纳入判断。')
    summary += f'\n\n材料覆盖：可靠正文 {m["reliableBody"]}/{count}，可靠封面 {m["reliableCover"]}/{count}'+(f'，另有 {m["pendingOcr"]} 篇等待完成 OCR' if m['pendingOcr'] else '')+'。'
    pills = [dict(label=l,value=v,isWarning=w) for l,v,w in [('发布',f'{count} 篇',False),('观看',whole(views),False),('互动率',eng_text,eng is None),('收藏',str(saves),False),('封面点击率','样本不足' if ccr is None else f'{ccr:g}%',ccr is None or ccr<2 or ccr>50)]]
    if ccr is not None and ccr > 50: pills[-1]['warningText']='样本较小'
    def card(n, index, is_top):
        analysis = note_analysis(n, avg, eng or 0, is_top)
        no_average = note_analysis(n, avg, None, is_top)
        keys = ['dataAnalysis','contentAnalysis','followUp'] if is_top else ['problemAnalysis','suggestion','rewrite']
        texts = {k: (analysis[k] if k in {'dataAnalysis','problemAnalysis'} else no_average[k]) for k in keys}
        return dict(id=n['id'],index=index+1,title=n.get('title') or '无标题',
                    **{k:n.get(k) for k in ('views','likes','saves','comments')},engagement=engagement_rate(n,1),
                    hasContent=analysis['materialEvidence']['hasEffectiveBody'],materialEvidence=analysis['materialEvidence'],tags=analysis['tags'],**texts)
    all_notes = []
    for n in notes:
        a = note_analysis(n,avg,eng,n in top,n in problem)
        all_notes.append(dict(id=n['id'], title=n.get('title') or '无标题', publishDate=n.get('publish_date',''),
                             **{k:n.get(k) for k in ('views','likes','saves','comments','shares')},engagement=engagement_rate(n,1),
                             **a,hasContent=a['materialEvidence']['hasEffectiveBody']))
    actions = [dict(direction='记录标题与指标候选方向',description=paragraphs('根据当前周期 TOP 内容的标题文本和真实指标记录待验证假设。排序只说明本期相对位置，后续需要新内容数据验证。'),example='每次只调整一个标题文本变量，并记录新内容表现'),
               dict(direction='补齐材料缺口',description=paragraphs(f'当前可靠正文 {m["reliableBody"]}/{count}，可靠封面 {m["reliableCover"]}/{count}。优先补齐材料后生成新报告，历史快照保持不变。'),example=f'先完成 {m["pendingOcr"]} 篇正文图片 OCR' if m['pendingOcr'] else '确认正文来源和封面角色'),
               dict(direction='逐项验证候选原因',description=paragraphs('标题、正文和视觉原因分开验证。缺少对应材料时保留为假设，不写成确定结论。'),example='标题用新内容数据验证，正文引用原文，视觉读取可靠图片')]
    return dict(conclusion=conclusion,keyData=dict(summary=paragraphs(summary),pills=pills),allNotes=all_notes,
                topNotes=[card(n,i,True) for i,n in enumerate(top)] if settings['includeNotes'] else [],
                problemNotes=[card(n,i,False) for i,n in enumerate(problem)] if settings['includeProblemNotes'] else [],
                ruleEvidence=rules,nextActions=actions if settings['includeActions'] else [])


CAPABILITY_LABELS = dict(dataFacts='数据事实',titleText='标题文本',titleTextObservation='标题文本观察',bodyStructure='正文结构',bodyOpening='正文开头',bodyEnding='正文结尾',bodyCta='行动引导',coverVisual='封面视觉',bodyVisual='正文图片')


def render_markdown(report, display):
    settings = display['settings']
    lines = [f'# {display["accountName"].strip()} 运营周报',f'周期：{display["periodLabel"]}','版本：本地版']
    def section(heading,value): lines.extend([f'## {heading}',value or '暂无可确认的分析。'])
    section('本期复盘',report['conclusion']); section('关键数据与数据依据',report['keyData']['summary'])
    lines.append(' · '.join(f'{m["label"]}：{m["value"]}' for m in display['overviewMetrics']['primary']+display['overviewMetrics']['secondary']))
    if settings['includeNotes'] or settings['includeDetail']:
        section('本期内容表现',f'本期全部 {len(report["allNotes"])} 篇。')
        top_ids={n['id'] for n in report['topNotes']}
        for n in sorted(report['allNotes'],key=lambda n:n['publishDate'] or '9999'):
            lines.extend([f'### {n["title"].strip() or "无标题"}',f'{n["publishDate"] or "日期未记录"} · 阅读 {whole(n["views"]) if n["views"] is not None else "暂无数据"} · 互动 {whole(interaction_count(n)) if interaction_count(n) is not None else "暂无数据"}'+(' · TOP 内容' if n['id'] in top_ids else '')])
            if settings['includeDetail']:
                for key,label in [('dataAnalysis','数据判断'),('contentAnalysis','关注点'),('followUp','下一篇建议'),('rewrite','选题方向')]:
                    if n.get(key): lines.append(f'**{label}**：{n[key].strip()}')
                m=n['materialEvidence']; caps=[CAPABILITY_LABELS.get(k,k) for k,v in m['allowedCapabilities'].items() if v]
                lines.append(f'材料提示：材料等级 {m["materialLevel"]}，允许分析 {"、".join(caps)}')
    if settings['includeProblemNotes']:
        section('候选问题内容','进入候选集合只表示需要核对，不直接认定内容质量差。' if report['problemNotes'] else '暂无需要关注的问题内容。')
        for n in report['problemNotes']:
            lines.extend([f'### {n["title"].strip() or "无标题"}',f'阅读 {metric(n["views"])} · 赞 {metric(n["likes"])} · 藏 {metric(n["saves"])} · 评论 {metric(n["comments"])}'])
            if settings['includeDetail']: lines.extend(n[k].strip() for k in ('problemAnalysis','suggestion','rewrite'))
    if settings['includeActions']:
        section('下周计划','' if report['nextActions'] else '当前未启用下周行动模块。')
        for a in report['nextActions']: lines.extend([f'### {a["direction"]}',f'要做什么：{a["description"].strip()}',f'看什么结果：{a["example"].strip() or "待补充指标"}'])
    return '\n\n'.join(s for s in lines if s)+'\n'
