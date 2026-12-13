"""项目路径与运行时配置的单一来源。"""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DB_DIR = DATA_DIR / "database"

_env_db_path = os.environ.get("FUPAN_DB_PATH")
DB_PATH = Path(_env_db_path).expanduser() if _env_db_path else DB_DIR / "xhs_data.db"

# Explicit application activation; ignored local record contains paths, no secrets.
import json
RUNTIME_FILE = Path(os.environ.get('FUPAN_RUNTIME_FILE', str(DATA_DIR / 'phase3-runtime.json'))).expanduser()
PHASE3_ENABLED = os.environ.get('FUPAN_APPLICATION_MODE') == 'true'
APPLICATION_TARGET_PATH = None
if RUNTIME_FILE.is_file():
    runtime = json.loads(RUNTIME_FILE.read_text(encoding='utf-8'))
    if runtime.get('format_version') != 1 or runtime.get('schema_version') != 9:
        raise RuntimeError('新版运行记录无效，请使用恢复工具检查')
    target = Path(runtime['target']).expanduser().resolve()
    if _env_db_path and Path(_env_db_path).expanduser().resolve() != target:
        raise RuntimeError('数据库环境路径与新版运行记录冲突')
    DB_PATH = target
    APPLICATION_TARGET_PATH = target
    PHASE3_ENABLED = True
