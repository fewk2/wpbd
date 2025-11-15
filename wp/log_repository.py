"""
结构化日志存储 - 基于SQLite的日志仓库
负责日志的持久化、查询、统计与导出能力
"""
import os
import sqlite3
import json
import csv
import io
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 500


def _default_appdata_dir() -> str:
    """回退版的应用数据目录（避免循环依赖 core_service）"""
    base = os.getenv('APPDATA') or os.path.expanduser('~')
    path = os.path.join(base, 'BaiduPanTool')
    os.makedirs(path, exist_ok=True)
    return path


def _to_level_list(levels: Optional[Iterable[str]]) -> Optional[List[str]]:
    if levels is None:
        return None
    if isinstance(levels, str):
        raw = [item.strip() for item in levels.split(',') if item.strip()]
    else:
        raw = [str(item).strip() for item in levels if str(item).strip()]
    if not raw:
        return None
    return [item.upper() for item in raw]


class LogRepository:
    """结构化日志仓库"""

    def __init__(self, db_path: Optional[str] = None):
        storage_dir = _default_appdata_dir()
        if db_path is None:
            db_path = os.path.join(storage_dir, 'logs.db')
        else:
            parent = os.path.dirname(db_path)
            if parent:
                os.makedirs(parent, exist_ok=True)

        self.db_path = db_path
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._initialize()

    # ------------------------------------------------------------------
    # 初始化 & 基础工具
    # ------------------------------------------------------------------
    def _initialize(self):
        with self._lock:
            cursor = self._conn.cursor()
            cursor.execute('PRAGMA journal_mode=WAL')
            cursor.execute('PRAGMA synchronous=NORMAL')
            cursor.execute(
                '''
                CREATE TABLE IF NOT EXISTS logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    level TEXT NOT NULL,
                    source TEXT NOT NULL,
                    account TEXT,
                    operation_type TEXT,
                    message TEXT NOT NULL,
                    context TEXT,
                    session_tag TEXT
                )
                '''
            )
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_logs_timestamp ON logs(timestamp)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_logs_level ON logs(level)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_logs_account ON logs(account)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_logs_operation ON logs(operation_type)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_logs_source ON logs(source)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_logs_session ON logs(session_tag)')
            self._conn.commit()

    def close(self):
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def insert(self,
               *,
               message: str,
               level: str = 'INFO',
               source: str = 'core_service',
               account: Optional[str] = None,
               operation_type: Optional[str] = None,
               context: Optional[Dict[str, Any]] = None,
               session_tag: Optional[str] = None,
               timestamp: Optional[str] = None) -> Dict[str, Any]:
        """插入一条日志并返回结构化记录"""
        ts = timestamp or datetime.utcnow().isoformat(timespec='seconds')
        lvl = (level or 'INFO').upper()
        ctx_json = json.dumps(context, ensure_ascii=False, sort_keys=True) if context else None

        with self._lock:
            cursor = self._conn.cursor()
            cursor.execute(
                '''
                INSERT INTO logs (timestamp, level, source, account, operation_type, message, context, session_tag)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                (ts, lvl, source, account, operation_type, message, ctx_json, session_tag)
            )
            self._conn.commit()
            entry_id = cursor.lastrowid

        return {
            'id': entry_id,
            'timestamp': ts,
            'level': lvl,
            'source': source,
            'account': account,
            'operation_type': operation_type,
            'message': message,
            'context': context or {},
            'session_tag': session_tag
        }

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def query(self,
              *,
              levels: Optional[Iterable[str]] = None,
              source: Optional[str] = None,
              keyword: Optional[str] = None,
              start_time: Optional[str] = None,
              end_time: Optional[str] = None,
              operation_type: Optional[str] = None,
              account: Optional[str] = None,
              session_tag: Optional[str] = None,
              tail_token: Optional[int] = None,
              page: int = 1,
              page_size: int = DEFAULT_PAGE_SIZE) -> Tuple[List[Dict[str, Any]], int, Dict[str, int], Optional[int], bool]:
        """
        查询日志并返回 (记录列表, 总数, 按级别统计, 下一尾随token, 是否还有更多)
        """
        normalized_levels = _to_level_list(levels)
        page = max(page, 1)
        page_size = max(1, min(page_size, MAX_PAGE_SIZE))
        offset = 0 if tail_token is not None else (page - 1) * page_size

        clauses: List[str] = []
        params: List[Any] = []

        if normalized_levels:
            placeholders = ','.join('?' for _ in normalized_levels)
            clauses.append(f"level IN ({placeholders})")
            params.extend(normalized_levels)

        if source:
            clauses.append('source = ?')
            params.append(source)

        if operation_type:
            clauses.append('operation_type = ?')
            params.append(operation_type)

        if account:
            clauses.append('account = ?')
            params.append(account)

        if session_tag:
            clauses.append('session_tag = ?')
            params.append(session_tag)

        if start_time:
            clauses.append('timestamp >= ?')
            params.append(start_time)

        if end_time:
            clauses.append('timestamp <= ?')
            params.append(end_time)

        if keyword:
            clauses.append('(message LIKE ? OR context LIKE ?)')
            like_expr = f"%{keyword}%"
            params.extend([like_expr, like_expr])

        if tail_token is not None:
            clauses.append('id > ?')
            params.append(tail_token)

        where_clause = ' AND '.join(clauses) if clauses else '1=1'

        with self._lock:
            cursor = self._conn.cursor()
            cursor.execute(f'SELECT COUNT(*) FROM logs WHERE {where_clause}', params)
            total = cursor.fetchone()[0]

            cursor.execute(
                f'''
                SELECT id, timestamp, level, source, account, operation_type, message, context, session_tag
                FROM logs
                WHERE {where_clause}
                ORDER BY id ASC
                LIMIT ? OFFSET ?
                ''',
                params + [page_size, offset]
            )
            rows = cursor.fetchall()

            level_counts: Dict[str, int] = {}
            cursor.execute(
                f'''
                SELECT level, COUNT(*)
                FROM logs
                WHERE {where_clause}
                GROUP BY level
                ''',
                params
            )
            for level_value, count in cursor.fetchall():
                level_counts[level_value] = count

        records: List[Dict[str, Any]] = []
        for row in rows:
            context_raw = row['context']
            context_obj: Dict[str, Any] = {}
            if context_raw:
                try:
                    context_obj = json.loads(context_raw)
                except json.JSONDecodeError:
                    context_obj = {'raw': context_raw}
            records.append({
                'id': row['id'],
                'timestamp': row['timestamp'],
                'level': row['level'],
                'source': row['source'],
                'account': row['account'],
                'operation_type': row['operation_type'],
                'message': row['message'],
                'context': context_obj,
                'session_tag': row['session_tag']
            })

        next_token = records[-1]['id'] if records else tail_token
        has_more = (offset + len(records)) < total

        return records, total, level_counts, next_token, has_more

    # ------------------------------------------------------------------
    # 批量/导出
    # ------------------------------------------------------------------
    def fetch_all(self, **filters) -> List[Dict[str, Any]]:
        """获取匹配过滤条件的全部日志（按ID升序）"""
        records: List[Dict[str, Any]] = []
        next_tail = filters.pop('tail_token', None)
        page_size = filters.pop('page_size', MAX_PAGE_SIZE)
        page = filters.pop('page', 1)

        while True:
            chunk, _, _, next_tail_token, has_more = self.query(
                tail_token=next_tail,
                page=page if next_tail is None else 1,
                page_size=page_size,
                **filters
            )
            records.extend(chunk)
            if not has_more:
                break
            next_tail = next_tail_token
            page = 1
        return records

    def export_json(self, **filters) -> str:
        data = self.fetch_all(**filters)
        return json.dumps(data, ensure_ascii=False, indent=2)

    def export_csv(self, **filters) -> str:
        data = self.fetch_all(**filters)
        if not data:
            return ''
        output = io.StringIO()
        fieldnames = ['id', 'timestamp', 'level', 'source', 'account', 'operation_type', 'message', 'context', 'session_tag']
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        for row in data:
            context_val = row['context']
            if isinstance(context_val, dict):
                context_serialized = json.dumps(context_val, ensure_ascii=False, sort_keys=True)
            else:
                context_serialized = context_val
            writer.writerow({
                'id': row['id'],
                'timestamp': row['timestamp'],
                'level': row['level'],
                'source': row['source'],
                'account': row['account'],
                'operation_type': row['operation_type'],
                'message': row['message'],
                'context': context_serialized or '',
                'session_tag': row['session_tag'] or ''
            })
        return output.getvalue()

    # ------------------------------------------------------------------
    # 维护 & 统计
    # ------------------------------------------------------------------
    def clear(self):
        with self._lock:
            self._conn.execute('DELETE FROM logs')
            self._conn.commit()

    def prune(self, days: int = 30) -> int:
        cutoff = datetime.utcnow() - timedelta(days=days)
        cutoff_str = cutoff.isoformat(timespec='seconds')
        with self._lock:
            cursor = self._conn.cursor()
            cursor.execute('SELECT COUNT(*) FROM logs WHERE timestamp < ?', (cutoff_str,))
            count = cursor.fetchone()[0]
            cursor.execute('DELETE FROM logs WHERE timestamp < ?', (cutoff_str,))
            self._conn.commit()
        return count

    def latest_id(self) -> Optional[int]:
        with self._lock:
            cursor = self._conn.cursor()
            cursor.execute('SELECT MAX(id) FROM logs')
            row = cursor.fetchone()
            return row[0] if row and row[0] is not None else None

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            cursor = self._conn.cursor()
            cursor.execute('SELECT COUNT(*) FROM logs')
            total = cursor.fetchone()[0]

            cursor.execute('SELECT level, COUNT(*) FROM logs GROUP BY level')
            by_level = {level: count for level, count in cursor.fetchall()}

            cursor.execute('SELECT operation_type, COUNT(*) FROM logs GROUP BY operation_type')
            by_operation = {op or '': count for op, count in cursor.fetchall() if count}

            cursor.execute('SELECT MAX(timestamp) FROM logs')
            latest_ts = cursor.fetchone()[0]

        return {
            'total': total,
            'by_level': by_level,
            'by_operation': by_operation,
            'latest_timestamp': latest_ts
        }
