"""Compose the existing v1 report envelope; no schema evolution."""
from reports.facts import overview
from reports.templates import build_report, render_markdown

BUSINESS_RULES_VERSION = 'r6-2026-07-14'
DEFAULT_SETTINGS = dict(timeRange='week',customStart='',customEnd='',includeNotes=True,
                        includeProblemNotes=True,includeDetail=True,includeActions=True,tone='direct')


def build_document(notes, account, period, settings):
    scope = {'accounts': [account]}
    display = dict(accountId=account['id'],accountName=account['name'],periodLabel=period['label'],
                   overviewMetrics=overview(notes),period=period,accountScope=scope,settings=settings)
    report = build_report(notes,settings,period['label'])
    rules = report.get('ruleEvidence',{}).get('metrics',{})
    count = rules.get('sample_size')
    def safe(n):
        return dict(id=n['id'],accountId=None,title=n['title'],
                    **{k:n.get(k) for k in ('views','likes','saves','comments','engagement')})
    facts = dict(metrics={**display['overviewMetrics'],'ruleMetrics':rules},
                 topContent=[safe(n) for n in report['topNotes']],problemContent=[safe(n) for n in report['problemNotes']],
                 accountRankings=[],contentPatterns=[],sampleStatus=dict(status='unknown' if count is None else 'sufficient' if count>=3 else 'insufficient',count=count),
                 evidenceObjects=[dict(noteId=n['id'],metric='views',value=n['views']) for n in report['topNotes']],
                 evidenceNoteIds=list(dict.fromkeys(rules.get('evidence_note_ids',[])+[n['id'] for n in report['topNotes']])),
                 sourcePeriod={k:period[k] for k in ('dateFrom','dateTo','timezone')},businessRulesVersion=BUSINESS_RULES_VERSION)
    config=dict(modules=dict(keyData=True,topNotes=settings['includeNotes'],problemNotes=settings['includeProblemNotes'],detail=settings['includeDetail'],actions=settings['includeActions']),tone=settings['tone'],generation=dict(mode='local'))
    return dict(create=dict(reportType='single',generationMode='local',title=f'{account["name"]} 运营周报',accountScope=scope,period=period,configuration=config,
                            businessRulesVersion=BUSINESS_RULES_VERSION,reportSchemaVersion=1,applicationVersion='2.0.0+r9',sourceReportId=None),
                complete=dict(factsSnapshot=facts,contentSnapshot=dict(renderer='single-weekly-v1',report=report,display=display,markdown=render_markdown(report,display))))
