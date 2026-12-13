"""Matrix facts and local copy. Same rules as the retained matrix presentation."""
import math
from business_rules import aggregate_metrics, interaction_count, engagement_rate
from material_evidence import evaluate_material_evidence
from reports.facts import classify, cover_click_rate, material_summary, round_number
from reports.templates import whole as format_whole

def whole(value):
    return "暂无数据" if value is None else format_whole(value)

def total(notes, key):
    values = [n.get(key) for n in notes if n.get(key) is not None]
    return sum(values) if values else None



def build_matrix(notes, accounts):
    if not notes:
        return dict(hasData=False, conclusion='本周期暂无有数据账号，请调整时间范围或先导入数据。',
                    coreMetrics={}, accountTiers={}, topNotes=[], contentOpportunities=[], nextActions=[])
    all_metrics = []
    total_views = total(notes, 'views')
    average = total_views / sum(n.get('views') is not None for n in notes) if total_views is not None else None
    for account in accounts:
        group = [n for n in notes if n['account_id'] == account['id']]
        if not group:
            continue
        values = aggregate_metrics(group)
        views = total(group, 'views')
        rate = values['engagement_rate']
        all_metrics.append(dict(id=account['id'], accountId=str(account['id']), name=account['name'],
                                noteCount=len(group), totalViews=views, totalEng=values['total_interactions'] if any(interaction_count(n) is not None for n in group) else None,
                                avgEng=rate, avgViews=views / sum(n.get('views') is not None for n in group) if views is not None else None, topNote=group[0],
                                ccr=cover_click_rate(group), engagementScore=rate * math.log1p(views) if rate is not None and views is not None else None,
                                performanceRatio=views / len(group) / average if average and views is not None else None))
    comparable = [m['avgEng'] for m in all_metrics if m['avgEng'] is not None]
    avg_eng = sum(comparable) / len(comparable) if comparable else 0
    known_views = [m['avgViews'] for m in all_metrics if m['avgViews'] is not None]
    avg_views = sum(known_views) / len(known_views) if known_views else 0
    tiers = {k: [] for k in ('top', 'stable', 'needsImprovement', 'risk')}
    for item in all_metrics:
        rate, views = item['avgEng'], item['avgViews']
        tier = ('risk' if rate is None or views is None or (rate < avg_eng * .7 and views < avg_views * .7)
                else 'top' if rate >= avg_eng * 1.15 and views >= avg_views * 1.15
                else 'needsImprovement' if rate < avg_eng * .7 or views < avg_views * .7 else 'stable')
        item['tier'] = tier
        tiers[tier].append(item)
    for tier, group in tiers.items():
        group.sort(key=lambda m: (m['totalViews'] or 0) if tier == 'risk' else m['engagementScore'] or 0, reverse=True)
    top, _, classification = classify(notes)
    names = {a['id']: a['name'] for a in accounts}
    top_notes = [dict(id=n['id'], accountId=n['account_id'], title=n['title'] or '无标题',
                      accountName=names[n['account_id']], **{k: n.get(k) for k in ('views', 'likes', 'saves', 'comments')},
                      interactions=interaction_count(n), engagement=round_number(engagement_rate(n)) if engagement_rate(n) is not None else None,
                      ccr=n['cover_click_rate'] * 100 if n.get('cover_click_rate') is not None else None,
                      materialEvidence=evaluate_material_evidence(n)) for n in top]
    summary = material_summary(notes)
    leaders = '、'.join(m['name'] for m in tiers['top'])
    conclusion = (f'本期有数据的账号共 {len(all_metrics)} 个，发布 {len(notes)} 篇笔记，累计阅读 {whole(total_views)}。'
                  + (f'{leaders} 的篇均阅读和互动率高于本期有数据账号的平均值。' if leaders else '')
                  + '未对比上一周期，暂不判断整体涨跌。')
    if any(m['avgViews'] is None or m['avgEng'] is None for m in all_metrics):
        conclusion = '部分账号缺少可比较的阅读或互动指标，暂不判断整体表现；先核对已知指标与材料覆盖。'
    actions_by_tier = dict(top='加码测试', stable='保持观察', needsImprovement='优先诊断', risk='优先诊断')
    resources = [dict(rank=i+1, name=m['name'], action=actions_by_tier[m['tier']] if (total_views or 0) > 0 else '保持观察',
                      reason=f'{m["name"]} 本周发布 {whole(m["noteCount"])} 篇，阅读 {whole(m["totalViews"])}，互动率 '+('暂无数据' if m['avgEng'] is None else f'{m["avgEng"]:.1f}%'))
                 for i, m in enumerate(sorted(all_metrics, key=lambda m: m['totalViews'] or 0, reverse=True))]
    need = '、'.join(m['name'] for m in tiers['needsImprovement'])
    risk = '、'.join(m['name'] for m in tiers['risk'])
    actions = [dict(direction='账号动作建议', description='；'.join(f'{r["name"]}：{r["action"]}，{r["reason"]}' for r in resources[:5]) if (total_views or 0) > 0 else '当前证据不足，保持观察。', example='按真实阅读、发布量和互动率判断下周动作' if (total_views or 0) > 0 else '先补充有效阅读数据'),
               dict(direction='重点优化方向', description=f'{need} 互动率或阅读量低于当前矩阵均值。标题和指标只形成待验证方向，补充正文与可靠封面后再检查内容原因。' if need else '当前指标可继续观察。内容方向只作为待验证候选，不推断正文和视觉原因。', example='一次只验证一个标题或内容变量'),
               dict(direction='需要复盘的账号', description=f'{risk} 当前周期数据偏低，需单独核对指标和材料覆盖。' if risk else '本周无明显风险账号，保持监测即可。', example=f'可靠正文 {summary["reliableBody"]}/{summary["total"]}，可靠封面 {summary["reliableCover"]}/{summary["total"]}')]
    aggregate = aggregate_metrics(notes)
    return dict(hasData=True, conclusion=conclusion,
                coreMetrics=dict(accountCount=len(all_metrics), totalNotes=len(notes), totalViews=total_views,
                                 totalEng=aggregate['total_interactions'] if any(interaction_count(n) is not None for n in notes) else None, avgEng=round_number(aggregate['engagement_rate']) if aggregate['engagement_rate'] is not None else None,
                                 ccr=cover_click_rate(notes), topNotesCount=len(top_notes)),
                accountTiers=tiers, topNotes=top_notes, contentClassification=classification,
                contentOpportunities=[dict(accountName=m['name'], direction=f'待验证方向：「{m["topNote"]["title"]}」为本期阅读领先标题，可用新内容数据小范围验证', note=m['topNote']) for m in tiers['top'][:3]],
                nextActions=actions, resourceAllocation=resources, materialSummary=summary)


def markdown(report, label):
    lines = ['# 矩阵运营周报', f'周期：{label}', '## 整体诊断', report['conclusion']]
    if report['hasData']:
        m = report['coreMetrics']
        lines += ['## 核心指标', '\n'.join(f'- {label}：{value}' for label, value in (
            ('有数据账号', str(m['accountCount'])+' 个'), ('总发布数', str(m['totalNotes'])+' 篇'),
            ('总阅读', whole(m['totalViews'])), ('总互动', whole(m['totalEng'])),
            ('加权互动率', '暂无数据' if m['avgEng'] is None else str(m['avgEng'])+'%'), ('TOP 内容数', str(m['topNotesCount'])+' 篇'))), '## 账号表现分层']
        for tier, title in (('top', '头部账号'), ('stable', '稳定账号'), ('needsImprovement', '待提升账号'), ('risk', '需核对账号')):
            if report['accountTiers'][tier]:
                lines += ['### '+title, '\n'.join(f'- {a["name"]}：阅读 {whole(a["totalViews"])}，互动率 '+('暂无数据' if a['avgEng'] is None else f'{a["avgEng"]:.1f}%') for a in report['accountTiers'][tier])]
        lines += ['## TOP 内容']
        for note in report.get('topNotes', []):
            lines += [f'- {note["accountName"]} · {note["title"]}：阅读 {whole(note["views"])}，互动 {whole(note["interactions"])}']
        lines += ['## 内容机会']
        lines.extend('- '+item['accountName']+'：'+item['direction'] for item in report.get('contentOpportunities', []))
        lines += ['## 资源安排']
        lines.extend('- '+item['name']+'：'+item['action']+'；'+item['reason'] for item in report.get('resourceAllocation', []))
        if report['nextActions']:
            lines += ['## 下周动作']
        for action in report['nextActions']:
            lines += ['**'+action['direction']+'**', action['description'], action.get('example', '')]
    return '\n\n'.join(lines).strip()+'\n'
