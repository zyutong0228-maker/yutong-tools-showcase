"""Cold application restore with explicit target and provenance checks."""
from pathlib import Path
from contextlib import closing
from application_db import ApplicationTarget
from db_governance import DatabaseGovernanceError,verify_backup,restore_backup


def restore_application(backup,target,backup_dir,*,confirm=False):
    target=Path(target).resolve();backup=Path(backup).resolve()
    metadata=verify_backup(backup)
    if Path(metadata.get('source_database','')).resolve()!=target:
        raise DatabaseGovernanceError('备份来源与指定新版目标不一致，拒绝覆盖')
    if metadata['schema_version'] not in (9, 10):
        raise DatabaseGovernanceError('新版库不能恢复为旧版本或合成版本')
    with closing(ApplicationTarget(target).connect()) as conn:
        if metadata['schema_version'] == 9 and conn.execute('PRAGMA user_version').fetchone()[0] == 10:
            from db_inventory import inventory_database
            from application_migrations import MIGRATIONS, MANIFEST
            before = inventory_database(backup, migrations=MIGRATIONS, manifest_path=MANIFEST)['tables']
            current = inventory_database(target, migrations=MIGRATIONS, manifest_path=MANIFEST)['tables']
            if any(current[name]['count'] for name in ('generation_jobs', 'generation_attempts', 'generation_artifacts')) or any(
                    current.get(name) != table for name, table in before.items() if name != 'schema_migrations'):
                raise DatabaseGovernanceError('升级后已有数据变化，禁止覆盖回v9；先完整备份并前向修复')
    ApplicationTarget(backup).connect().close()
    # Caller must stop the application before --confirm; SQLite's exclusive
    # lock additionally rejects active database transactions, not idle processes.
    return restore_backup(backup,target,backup_dir,confirm=confirm)
