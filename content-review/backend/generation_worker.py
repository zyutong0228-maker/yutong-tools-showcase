"""One bounded executor. SQLite claim versions arbitrate concurrent processes."""
from contextlib import closing
import logging
from threading import Event, Thread
import time

from application_db import ACTOR
from generation_service import GenerationService, CandidatePersistenceError
from report_service import ReportServiceError
from pilot_identity import ResourceNotFound

logger = logging.getLogger(__name__)


class GenerationWorker:
    def __init__(self, target, provider=None):
        self.target, self.provider = target, provider
        self.pending = None
        self.stop_event = Event()
        self.thread = Thread(target=self.run, name='generation-worker', daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.thread.join(timeout=3)

    def next_task(self):
        with closing(self.target.connect()) as conn:
            if conn.execute('PRAGMA user_version').fetchone()[0] != 10:
                return None
            return conn.execute('''SELECT j.job_id,u.external_subject AS subject FROM generation_jobs j
                JOIN users u ON u.id=j.created_by WHERE j.status='queued'
                OR (j.status='running' AND j.lease_until<=?) ORDER BY j.created_at LIMIT 1''', (time.time(),)).fetchone()

    def run_once(self):
        if self.pending:
            service, failure = self.pending
            try:
                service.store.candidate(failure.job_id, failure.version, failure.candidate)
                with service.store.transaction(True) as (conn, who):
                    service.store.fenced(conn, who, failure.job_id, failure.version)
                    conn.execute('UPDATE generation_jobs SET lease_until=0 WHERE job_id=?', (failure.job_id,))
            except (ReportServiceError, ResourceNotFound):
                self.pending = None
                return False
            except Exception:
                return False
            self.pending = None
        row = self.next_task()
        if row is None:
            return False
        service = GenerationService(self.target, row['subject'], self.provider)
        context = ACTOR.set(None)
        finished = Event()
        # The service owns fencing; heartbeat version is provided through claim callback below.
        original_claim = service.store.claim
        def claim(job_id):
            claimed = original_claim(job_id)
            if claimed:
                version = claimed['version']
                def renew():
                    while not finished.wait(20):
                        try:
                            service.store.heartbeat(job_id, version)
                        except Exception:
                            return
                Thread(target=renew, name='generation-heartbeat', daemon=True).start()
            return claimed
        service.store.claim = claim
        try:
            service.execute(row['job_id'])
        except CandidatePersistenceError as exc:
            self.pending = (service, exc)
        except ResourceNotFound:
            with closing(self.target.connect()) as conn, conn:
                conn.execute("UPDATE generation_jobs SET status='cancelled',claim_version=claim_version+1,lease_until=NULL WHERE job_id=? AND status IN ('queued','running')", (row['job_id'],))
        except Exception:
            # Preserve the last durable checkpoint. Never log content or auto-redeliver AI.
            logger.warning('generation checkpoint retained: %s', row['job_id'])
        finally:
            finished.set()
            ACTOR.reset(context)
        return True

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.run_once()
            except Exception:
                logger.warning('generation queue unavailable')
            self.stop_event.wait(1)
