"""Pure facts for the single local slice, reusing existing metric/material rules."""
from decimal import Decimal, ROUND_HALF_UP
from business_rules import aggregate_metrics, nullable_number, rank_top_content
from material_evidence import evaluate_material_evidence


def round_number(value, decimals=1):
    # Match JS toFixed: round the actual binary float, with ties away from zero.
    return float(Decimal.from_float(float(value)).quantize(Decimal(10) ** -decimals, rounding=ROUND_HALF_UP))


def aggregate(notes):
    result = aggregate_metrics(notes)
    if result['engagement_rate'] is not None:
        result['engagement_rate'] = round_number(result['engagement_rate'])
    return result


def cover_click_rate(notes):
    values = [nullable_number(n.get('cover_click_rate')) for n in notes
              if (nullable_number(n.get('views')) or 0) >= 5 and n.get('cover_click_rate') != '']
    values = [v * 100 for v in values if v is not None and 0 <= v <= 1]
    return round_number(sum(values) / len(values)) if values else None


def evidence(rule, status, label, metric, value, basis, notes, ids=(), reason=''):
    insufficient = status == 'insufficient'
    return dict(rule_id=rule, status=status, label='证据不足' if insufficient else label,
                metric_name=metric, metric_value=None if insufficient else value,
                comparison_basis=basis, sample_size=len(notes),
                evidence_note_ids=[] if insufficient else list(ids), reason=reason)


def classify(notes):
    top = rank_top_content(notes, limit=5)
    top_ids = {n['id'] for n in top}
    views = [v for n in notes if (v := nullable_number(n.get('views'))) is not None and v > 0]
    average = sum(views) / len(views) if views else None
    problems = [n for n in notes if n['id'] not in top_ids and
                (nullable_number(n.get('views')) or 0) > 0 and n['views'] < average * .5] if len(notes) >= 5 and average else []
    top_result = evidence('content.top.views', 'sufficient' if top else 'insufficient',
                          '按阅读数排序的 TOP 内容', 'views', top[0]['views'] if top else None,
                          '当前选择周期内的同一内容集合', notes, [n['id'] for n in top], 'TOP 仅表示排序结果')
    high = evidence('content.high_performance', 'insufficient', '', 'views', None,
                    '当前选择周期', notes, reason='当前缺少经过确认的统一阈值')
    problem = evidence('content.problem', 'limited' if problems else 'insufficient', '候选问题内容',
                       'views', problems[0]['views'] if problems else None,
                       '当前选择周期内阅读数低于平均值 50%，且排除 TOP 内容', notes,
                       [n['id'] for n in problems], '有效样本少于 5 篇，暂不筛选问题内容' if len(notes) < 5 else
                       '沿用现有低阅读规则并降级为候选结论')
    return top, problems[:5], {'metrics': aggregate(notes), 'top': top_result,
                              'highPerformance': high, 'problem': problem,
                              'viral': dict(status='insufficient', count=0, evidence_note_ids=[],
                                            reason='爆款阈值待产品负责人确认，TOP 排名不自动视为爆款')}


def material_summary(notes):
    states = [evaluate_material_evidence(n) for n in notes]
    return dict(total=len(notes), reliableBody=sum(s['hasEffectiveBody'] for s in states),
                reliableCover=sum(s['hasReliableCover'] for s in states),
                pendingOcr=sum(s['materialLevel'] == 'M3' for s in states))


def overview(notes):
    count = len(notes)
    views = sum(n.get('views') or 0 for n in notes)
    metrics = aggregate(notes)
    rate, ccr = metrics['engagement_rate'], cover_click_rate(notes)
    from reports.templates import whole
    return dict(avgEng=rate, noteCount=count,
                primary=[dict(label='可用笔记', value=count, icon='doc'),
                         dict(label='累计阅读', value=whole(views), icon='eye'),
                         dict(label='累计互动', value=whole(metrics['total_interactions']), icon='message')],
                secondary=[dict(label='发布笔记数', value=f'{count} 篇', icon='doc'),
                           dict(label='平均阅读数', value=f'{round_number(views/count):.1f}' if count else '0', icon='trend'),
                           dict(label='互动率', value='暂无数据' if rate is None else f'{rate:.1f}%', icon='percent'),
                           dict(label='封面点击率', value='样本不足' if ccr is None else f'{ccr:g}%', icon='target')])
