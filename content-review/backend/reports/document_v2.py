"""Server-owned report text, editable block IDs and versioned render projections."""
from copy import deepcopy

from business_rules import interaction_count
from reports.document import build_document, DEFAULT_SETTINGS, BUSINESS_RULES_VERSION
from reports.templates import CAPABILITY_LABELS, whole, metric
from reports.matrix import build_matrix, markdown as matrix_markdown
from report_service import ReportServiceError


def known_total(notes, key):
    values = [n.get(key) for n in notes if n.get(key) is not None]
    return sum(values) if values else None


def preserve_missing(document, notes):
    if not notes:
        return
    facts = document['complete']['factsSnapshot']
    facts['metricCoverage'] = {key: sum(n.get(key) is not None for n in notes) for key in ('views', 'likes', 'saves', 'comments', 'new_followers')}
    if document['create']['reportType'] != 'single':
        return
    content = document['complete']['contentSnapshot']
    report, overview = content['report'], content['display']['overviewMetrics']
    count = facts['metricCoverage']['views']
    views, saves = known_total(notes, 'views'), known_total(notes, 'saves')
    interactions = [interaction_count(n) for n in notes if interaction_count(n) is not None]
    total_interactions = sum(interactions) if interactions else None
    average = views / count if count else None
    show = lambda value: '暂无数据' if value is None else whole(value)
    overview['primary'][1]['value'] = show(views)
    overview['primary'][2]['value'] = show(total_interactions)
    overview['secondary'][1]['value'] = '暂无数据' if average is None else f'{average:.1f}'
    facts['metrics'].update(deepcopy(overview))
    rules = facts['metrics'].get('ruleMetrics', {})
    rules.update(total_views=views, total_interactions=total_interactions)
    if count != len(notes) or facts['metricCoverage']['saves'] != len(notes) or len(interactions) != len(notes):
        report['conclusion'] = f'本期 {len(notes)} 篇笔记，已有阅读指标 {count} 篇，已知阅读合计 {show(views)}；缺失指标保持为空，暂不据此判断完整表现。'
        report['keyData']['summary'] = report['conclusion'] + f' 已知收藏合计 {show(saves)}，已知互动合计 {show(total_interactions)}。'
        for pill in report['keyData']['pills']:
            if pill['label'] in ('观看', '收藏'):
                pill['value'] = show(views if pill['label'] == '观看' else saves)
        # Legacy templates used all-note denominators. Missing-data copies omit that comparison.
        for group in ('allNotes', 'topNotes', 'problemNotes'):
            for note in report[group]:
                import re
                for field in ('dataAnalysis', 'problemAnalysis'):
                    if field in note:
                        note[field] = re.sub(r'账号平均阅读[^。]*。|账号加权互动率[^。]*。', '', note[field])


def build(frozen, notes, command):
    settings = {**DEFAULT_SETTINGS, **command['configuration']}
    accounts, period = frozen['accounts'], frozen['period']
    if command['kind'] == 'single':
        document = build_document(notes, accounts[0], period, settings)
    else:
        report = build_matrix(notes, accounts)
        if not settings['includeActions']:
            report['nextActions'] = []
        # Keep raw source inputs out of presentation and immutable report JSON.
        for group in report['accountTiers'].values():
            for item in group:
                item['topNote'] = {k: v for k, v in item['topNote'].items() if k != 'material_source_evidence'}
        for item in report['contentOpportunities']:
            item['note'] = {k: v for k, v in item['note'].items() if k != 'material_source_evidence'}
        document = dict(create=dict(reportType='matrix', generationMode='local', title='矩阵运营周报',
                                    accountScope=dict(accounts=accounts), period=period,
                                    configuration=dict(modules=settings, tone=settings['tone']),
                                    businessRulesVersion=BUSINESS_RULES_VERSION, applicationVersion='2.0.0+phase4', sourceReportId=None),
                        complete=dict(factsSnapshot=dict(metrics=report['coreMetrics']),
                                      contentSnapshot=dict(report=report, display=dict(settings=settings), periodLabel=period['label'])))
    document['create']['reportSchemaVersion'] = 2
    document['create']['sourceReportId'] = command.get('sourceReportId')
    facts = document['complete']['factsSnapshot']
    facts.update(sources=frozen['sources'], readAt=frozen['readAt'], asOf=frozen['asOf'],
                 metricMeaning='周期内发布笔记当前累计指标' if not frozen['asOf'] else '可靠历史观测；缺失不以当前值替代',
                 missingPublishDateCount=frozen['missingPublishDateCount'], materialSummary=frozen['materialSummary'],
                 sourcePeriod=period, evidenceCoverage=dict(total=len(notes), analyzed=0),
                 units=dict(cover_click_rate='fraction', engagement_rate='percent'))
    if command['kind'] == 'matrix':
        # Presentation-only frozen directory. Never hydrate history from mutable notes.
        facts['noteSummaries'] = [dict(id=n['id'], accountId=n['account_id'],
                                      accountName=n.get('account_name', ''), title=n.get('title') or '无标题',
                                      publishDate=n.get('publish_date'), views=n.get('views')) for n in notes]
    content = document['complete']['contentSnapshot']
    content.update(renderer=command['kind']+'-weekly-v2', schemaVersion=2, acceptedClaims=[],
                   limitations=[], viewEdits={})
    preserve_missing(document, notes)
    refresh(document)
    return document


def from_history(report):
    """Only saved content is adapted. Never consult current notes or upgrade old trust."""
    document = dict(create={k: deepcopy(report[k]) for k in ('reportType', 'generationMode', 'title', 'accountScope', 'period', 'configuration', 'businessRulesVersion', 'reportSchemaVersion', 'applicationVersion')},
                    complete=dict(factsSnapshot=deepcopy(report['factsSnapshot']), contentSnapshot=deepcopy(report['contentSnapshot'])))
    document['create']['sourceReportId'] = report['reportId']
    if report['reportSchemaVersion'] == 2:
        return document
    content = document['complete']['contentSnapshot']
    baseline = content.get('report') or content.get('localReport')
    if not isinstance(baseline, dict):
        if report['reportType'] == 'single':
            fallback = build_document([], report['accountScope']['accounts'][0], report['period'], DEFAULT_SETTINGS)
            baseline = fallback['complete']['contentSnapshot']['report']
            content.setdefault('display', fallback['complete']['contentSnapshot']['display'])
        else:
            baseline = build_matrix([], report['accountScope']['accounts'])
        baseline['conclusion'] = content.get('markdown') or content.get('aiReport') or '旧报告没有可编辑文字。'

    content['report'] = baseline
    content.update(schemaVersion=2, renderer=report['reportType']+'-weekly-v2', acceptedClaims=[],
                   limitations=['此版本由旧历史文字另存；历史结论未重新授予AI可信身份。'], viewEdits=content.get('viewEdits', {}),
                   legacyMarkdown=content.get('markdown', ''))
    if report['reportType'] == 'single':
        display = content.setdefault('display', {})
        display.setdefault('accountName', report['accountScope']['accounts'][0]['name'])
        display.setdefault('periodLabel', report['period']['label'])
        display.setdefault('overviewMetrics', report['factsSnapshot'].get('metrics', {}))
        display['settings'] = {**DEFAULT_SETTINGS, **display.get('settings', {})}
        for key, default in [('conclusion', ''), ('keyData', {'summary': ''}), ('allNotes', []), ('topNotes', []), ('problemNotes', []), ('nextActions', [])]:
            baseline.setdefault(key, default)
    document['create']['reportSchemaVersion'] = 2
    refresh(document)
    return document


def text_fields(document):
    content = document['complete']['contentSnapshot']
    report = content['report']
    fields = {'conclusion': (report, 'conclusion')}
    if document['create']['reportType'] == 'single':
        fields['keyDataSummary'] = (report['keyData'], 'summary')
        for group in ('allNotes', 'topNotes', 'problemNotes'):
            for note in report.get(group, []):
                for key in ('dataAnalysis', 'contentAnalysis', 'followUp', 'problemAnalysis', 'suggestion', 'rewrite'):
                    if key in note:
                        # One block can appear in several views. apply_edits updates all instances.
                        fields[f'note:{note["id"]}:{key}'] = (note, key)
    for i, action in enumerate(report.get('nextActions', [])):
        for display_key, key in (('title', 'direction'), ('description', 'description'), ('example', 'example')):
            fields[f'action:local-action-{i}:{display_key}'] = (action, key)
    return fields


def apply_edits(document, edits):
    document = deepcopy(document)
    allowed = text_fields(document)
    if not isinstance(edits, dict) or set(edits) - set(allowed):
        raise ReportServiceError('invalid_report_edit', '只能编辑已展示的文字，指标和证据不可修改')
    for key, value in edits.items():
        if not isinstance(value, str) or len(value) > 20000:
            raise ReportServiceError('invalid_report_edit', '编辑内容格式或长度无效')
        target, field = allowed[key]
        target[field] = value
        if key.startswith('note:'):
            _, note_id, field = key.split(':')
            for group in ('allNotes', 'topNotes', 'problemNotes'):
                for note in document['complete']['contentSnapshot']['report'].get(group, []):
                    if str(note['id']) == note_id:
                        note[field] = value
    document['complete']['contentSnapshot']['viewEdits'].update(edits)
    refresh(document)
    return document


def add_ai(document, data, coverage):
    document = deepcopy(document)
    document['create']['generationMode'] = 'ai'
    content = document['complete']['contentSnapshot']
    claims = data['trust']['acceptedClaims']
    content.update(acceptedClaims=claims, limitations=data['trust']['limitations'],
                   aiTrust=dict(trustRulesVersion='p28f-v1', **data))
    report = content['report']
    inferences = [c['text'] for c in claims if c['claimType'] == 'inference']
    if inferences:
        report['conclusion'] += '\n\nAI合理推测：' + '；'.join(inferences)
    actions = [dict(direction='待验证方向', description=c['text'], example='在下一周期保留同口径数据核对')
               for c in claims if c['claimType'] == 'verification']
    if actions and content.get('display', {}).get('settings', {}).get('includeActions', True):
        report['nextActions'] = actions + report.get('nextActions', [])
    for group in ('allNotes', 'topNotes', 'problemNotes'):
        for note in report.get(group, []):
            related = [c for c in claims if str(note['id']) in [str(v) for v in c.get('noteIds', [])]]
            for claim_type, field, label in (('fact', 'dataAnalysis', 'AI核验补充'), ('inference', 'contentAnalysis', 'AI合理推测'), ('verification', 'followUp', 'AI待验证方向')):
                texts = [c['text'] for c in related if c['claimType'] == claim_type]
                if texts:
                    note[field] = (note.get(field, '')+'\n\n'+label+'：'+'；'.join(texts)).strip()
    document['complete']['factsSnapshot']['evidenceCoverage'] = coverage
    content['limitations'].append(f'事实统计覆盖 {coverage["total"]} 篇，AI逐篇证据覆盖 {coverage["analyzed"]} 篇；未提供的材料不作内容结论。')
    refresh(document)
    return document


def refresh(document):
    content = document['complete']['contentSnapshot']
    content['blocks'] = [dict(id=key, type='text', text=target.get(field, ''), editable=True,
                              source='user' if key in content.get('viewEdits', {}) else document['create']['generationMode'])
                         for key, (target, field) in text_fields(document).items()]
    content['blocks'].extend([dict(id='metrics', type='metrics', editable=False, values=document['complete']['factsSnapshot'].get('metrics', {})),
                              dict(id='sources', type='table', editable=False, rows=document['complete']['factsSnapshot'].get('sources', [])),
                              dict(id='limitations', type='limitations', editable=False, items=content.get('limitations', []))])
    if document['create']['reportType'] == 'matrix':
        content['markdown'] = matrix_markdown(content['report'], document['create']['period']['label'])
        if content.get('limitations'):
            content['markdown'] += '\n## 证据限制\n\n'+'；'.join(content['limitations'])+'\n'
        if content.get('legacyMarkdown'):
            content['markdown'] += '\n## 旧版本原文（历史记录，未重新核验）\n\n'+content['legacyMarkdown']+'\n'
        return
    report, display = content['report'], content['display']
    top_ids = {n['id'] for n in report['topNotes']}
    def card(note):
        m = note.get('materialEvidence', {})
        caps = [CAPABILITY_LABELS.get(k, k) for k, v in m.get('allowedCapabilities', {}).items() if v]
        return dict(note, interactions=interaction_count(note), publishDate=note.get('publishDate', ''),
                    isTop=note['id'] in top_ids, hasContent=note.get('hasContent', True),
                    materialHint=f'材料等级 {m.get("materialLevel", "M0")}，允许分析 {"、".join(caps)}',
                    metrics=' · '.join(label+' '+metric(note.get(key)) for key, label in (('views', '阅读'), ('likes', '赞'), ('saves', '藏'), ('comments', '评论'))),
                    editedFields=[k.split(':')[-1] for k in content.get('viewEdits', {}) if k.startswith(f'note:{note["id"]}:')])
    section = lambda items, empty: dict(items=items, empty=empty)
    model = dict(serverOwned=True, mode=document['create']['generationMode'], accountName=display['accountName'],
                 periodLabel=display['periodLabel'], overview=display['overviewMetrics'], settings=display['settings'],
                 conclusion=report['conclusion'], keyDataSummary=report['keyData']['summary'],
                 articles=sorted([card(n) for n in report['allNotes']], key=lambda n: n['publishDate'] or '9999'),
                 hasCompleteArticleSnapshot=True, topContent=section([card(n) for n in report['topNotes']], '暂无 TOP 内容数据。'),
                 problemContent=section([card(n) for n in report['problemNotes']], '暂无需要关注的问题内容。'),
                 actions=section([dict(id=f'local-action-{i}', title=a['direction'], description=a['description'], example=a['example']) for i, a in enumerate(report['nextActions'])], '当前未启用下周行动模块。'),
                 opportunities=section([], '当前证据不足'), limitations=content.get('limitations', []))
    content['viewModel'] = model
    content['markdown'] = render_model(model)
    if content.get('legacyMarkdown'):
        content['markdown'] += '\n## 旧版本原文（历史记录，未重新核验）\n\n'+content['legacyMarkdown']+'\n'


def render_model(model):
    settings = model['settings']
    lines = [f'# {model["accountName"]} 运营周报', f'周期：{model["periodLabel"]}', '版本：'+('AI 版' if model['mode'] == 'ai' else '本地版')]
    def section(title, text):
        lines.extend(['## '+title, text or '暂无可确认的分析。'])
    section('本周洞察' if model['mode'] == 'ai' else '本期复盘', model['conclusion'])
    section('关键数据与数据依据', model['keyDataSummary'])
    lines.append(' · '.join(f'{m["label"]}：{m["value"]}' for m in model['overview']['primary'] + model['overview']['secondary']))
    if settings['includeNotes'] or settings['includeDetail']:
        section('本期内容表现', f'本期全部 {len(model["articles"])} 篇。')
        for note in model['articles']:
            number = lambda v: '暂无数据' if v is None else whole(v)
            lines.extend(['### '+note['title'], f'{note["publishDate"] or "日期未记录"} · 阅读 {number(note["views"])} · 互动 {number(note["interactions"])}'+(' · TOP 内容' if note['isTop'] else '')])
            if settings['includeDetail']:
                for key, label in (('dataAnalysis', '数据判断'), ('contentAnalysis', '关注点'), ('followUp', '下一篇建议'), ('rewrite', '选题方向')):
                    if note.get(key):
                        lines.append(f'**{label}**：{note[key]}')
                lines.append('材料提示：'+note['materialHint'])
    if settings['includeProblemNotes']:
        section('候选问题内容', '进入候选集合只表示需要核对，不直接认定内容质量差。' if model['problemContent']['items'] else model['problemContent']['empty'])
        for note in model['problemContent']['items']:
            lines.extend(['### '+note['title'], note['metrics']])
            if settings['includeDetail']:
                lines.extend(note.get(key, '') for key in ('problemAnalysis', 'suggestion', 'rewrite'))
    if settings['includeActions']:
        section('下周计划', '' if model['actions']['items'] else model['actions']['empty'])
        for a in model['actions']['items']:
            lines.extend(['### '+a['title'], '要做什么：'+a['description'], '看什么结果：'+(a['example'] or '待补充指标')])
    if model['limitations']:
        section('证据限制', '；'.join(model['limitations']))
    return '\n\n'.join(filter(None, lines))+'\n'
