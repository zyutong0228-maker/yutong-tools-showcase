# 数据存储目录

本目录存放复盘神器 v2 的所有持久化数据，用于本机运行与恢复；真实数据库、备份和runtime不进入Git，两台电脑不会自动同步。

## 目录结构

```
data/
├── database/          # SQLite 数据库（账号、笔记、周数据）
│   ├── xhs_data.db    # 保留的旧库
│   └── xhs_data_phase3.db # 正式切换后才存在的新库（v10）
├── phase3-runtime.json # 本机显式激活记录，不进Git
├── backups/           # 一致性备份、恢复证明和私有演练副本
├── notes/             # 笔记正文、封面图等富文本内容
├── accounts/          # 账号截图、头像等素材
└── exports/           # 导出文件（周报、分析报告等）
```

## 备份建议

数据库备份和恢复使用 `scripts/db_admin.py`，该工具通过 SQLite Backup API 复制数据库，并校验 SHA-256、schema 版本和 `PRAGMA quick_check`。可使用 `python3 scripts/phase3_admin.py` 与 `python3 scripts/db_admin.py` 查看与管理数据库状态。
