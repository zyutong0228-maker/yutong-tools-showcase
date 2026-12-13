"""Synthetic-only capacity comparison; never opens the configured application DB."""
import os
os.environ['FUPAN_RUNTIME_FILE'] = '/tmp/fupan-phase4-capacity-unused-runtime'
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
# Test fixtures live in backend/tests since A6.
sys.path.insert(1, str(Path(__file__).resolve().parents[1] / 'backend' / 'tests'))
from contextlib import closing
import json
import resource
import tempfile
import time
import uuid
from test_application_foundation import application_fixture
from generation_service import GenerationService
from reports.source import snapshot
from reports.document import build_document, DEFAULT_SETTINGS
from report_service import ReportServiceError


def run(count):
    with tempfile.TemporaryDirectory(prefix='phase4-capacity-') as directory:
        target, proof = application_fixture(Path(directory))
        with closing(target.connect()) as conn, conn:
            conn.executemany('INSERT INTO notes(account_id,title,publish_date,views,likes,saves,comments) VALUES(1,?,?,?,?,?,?)',
                             [('虚构容量笔记'+str(i), '2026-09-01', 100, 2, 1, 0) for i in range(count-1)])
        service = GenerationService(target, proof['owner']['subject'], lambda *a, **k: (_ for _ in ()).throw(AssertionError('no AI')))
        command = dict(requestId=str(uuid.uuid4()), kind='single', mode='local', accountIds=[1], period=dict(mode='week', timezone='Asia/Shanghai'), configuration={})
        start = time.perf_counter()
        preview = service.preview(command)
        preview_seconds = time.perf_counter()-start
        with service.store.transaction() as (conn, who):
            frozen, notes, _ = snapshot(conn, who, command, service.store.subject)
        start = time.perf_counter()
        baseline = build_document(notes, frozen['accounts'][0], frozen['period'], DEFAULT_SETTINGS)
        baseline_seconds = time.perf_counter()-start
        baseline_bytes = len(json.dumps(baseline, ensure_ascii=False).encode())
        start = time.perf_counter()
        try:
            service.submit(command)
            outcome = 'saved'
        except ReportServiceError as exc:
            outcome = exc.code
        return dict(noteCount=preview['noteCount'], previewSeconds=round(preview_seconds,3), legacyRenderSeconds=round(baseline_seconds,3),
                    legacyDocumentBytes=baseline_bytes, submitSeconds=round(time.perf_counter()-start,3), outcome=outcome,
                    peakRssBytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)

if __name__ == '__main__':
    print(json.dumps([run(1000), run(10000)], ensure_ascii=False, indent=2))
