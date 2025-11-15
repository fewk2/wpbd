# Logging Backend Implementation

## Overview

This implementation adds a comprehensive structured logging backend to the Baidu Netdisk automation system. All logs are now persisted in a SQLite database with rich querying, filtering, and export capabilities.

## Features

### 1. Structured Log Storage
- **SQLite-based**: All logs stored in `{APPDATA}/BaiduPanTool/logs.db`
- **Persistent**: Logs survive process restarts
- **Indexed**: Fast queries on level, source, account, operation_type, timestamp
- **Thread-safe**: Uses WAL mode for concurrent access

### 2. Rich Log Context
Each log entry contains:
- Timestamp (ISO format, UTC)
- Level (INFO, WARNING, ERROR, DEBUG, SUCCESS)
- Source (core_service, adapter, transfer_worker, share_worker, api, recursive)
- Account name
- Operation type (transfer, share, recursive, login, etc.)
- Human-readable message
- JSON context (task details, error codes, etc.)
- Session tag for grouping related operations

### 3. Intelligent Logging
- **Auto-level detection**: Automatically infers log level from message emoji/keywords
  - ❌, 失败, 异常 → ERROR
  - ⚠, 警告 → WARNING
  - ✅, 🎉, 成功 → SUCCESS
- **Broadcast to listeners**: Log events can be subscribed to for real-time monitoring
- **Backward compatible**: Existing `service.log()` calls work without changes

### 4. Query API
Comprehensive `/api/logs/query` endpoint with:
- **Filtering**: by level, source, keyword, time range, operation type, account, session
- **Pagination**: Configurable page size (default 100, max 500)
- **Tail mode**: Incremental polling with `tail_token` for real-time monitoring
- **Export**: Direct CSV/JSON export from query results
- **Statistics**: Aggregated counts by level and operation type

### 5. Management API
- `/api/logs/stats`: Get overall statistics
- `/api/logs/export`: Export all matching logs
- `/api/logs/clear`: Clear all logs
- `/api/logs/prune`: Remove logs older than N days

## Usage Examples

### Python API

```python
from wp.core_service import CoreService

service = CoreService(cookie, config, account='main')

# Basic logging (auto-level detection)
service.log('转存任务已启动')  # Inferred as INFO

# Explicit level and context
service.log('转存失败', level='ERROR', operation_type='transfer', 
            context={'errno': -1, 'link': 'https://...'})

# Convenience methods
service.log_transfer('开始处理任务', context={'count': 10})
service.log_share('分享完成', context={'link': 'https://...'})
service.log_recursive('遍历目录', context={'path': '/data'})
```

### REST API

```bash
# Query logs with filters
curl -H "X-API-Key: your_key" \
  "http://localhost:5000/api/logs/query?level=ERROR&operation_type=transfer&page=1&page_size=50"

# Search by keyword
curl -H "X-API-Key: your_key" \
  "http://localhost:5000/api/logs/query?keyword=失败"

# Tail mode (incremental polling)
curl -H "X-API-Key: your_key" \
  "http://localhost:5000/api/logs/query?tail_token=150"

# Export as CSV
curl -H "X-API-Key: your_key" \
  "http://localhost:5000/api/logs/export?format=csv&operation_type=transfer" \
  -o transfer_logs.csv

# Get statistics
curl -H "X-API-Key: your_key" \
  "http://localhost:5000/api/logs/stats"

# Prune old logs
curl -H "X-API-Key: your_key" -X POST \
  -H "Content-Type: application/json" \
  -d '{"days": 30}' \
  "http://localhost:5000/api/logs/prune"
```

## File Structure

```
wp/
├── log_repository.py       # SQLite-based log storage layer
├── core_service.py          # Enhanced with structured logging
├── api_server.py            # Log query/management API endpoints
└── LOGGING_API.md           # Detailed API documentation

tests/
├── test_logging_backend.py  # Unit tests for LogRepository
└── test_logs_api.py          # Integration tests for API endpoints
```

## Key Components

### LogRepository (`log_repository.py`)
- `insert()`: Store a log entry
- `query()`: Query logs with filters, pagination, tail mode
- `export_json()` / `export_csv()`: Export logs
- `stats()`: Get aggregated statistics
- `prune()`: Remove old logs
- `clear()`: Clear all logs

### CoreService Enhancements (`core_service.py`)
- Enhanced `log()` method with level inference and persistence
- `log_transfer()` / `log_share()` / `log_recursive()`: Convenience methods
- `add_log_listener()`: Subscribe to log events
- Shared `LogRepository` instance across all service instances

### API Endpoints (`api_server.py`)
- `GET /api/logs/query`: Query logs (supports JSON and CSV output)
- `GET /api/logs/export`: Export all matching logs
- `GET /api/logs/stats`: Get statistics
- `POST /api/logs/clear`: Clear all logs
- `POST /api/logs/prune`: Prune old logs

## Testing

```bash
# Run backend tests
python -m unittest tests.test_logging_backend -v

# Run API tests
python -m unittest tests.test_logs_api -v

# Run all tests
python -m unittest discover -s tests -v
```

## Best Practices

1. **Use tail mode for monitoring**: Instead of polling all logs, use `tail_token` for incremental updates
2. **Regular maintenance**: Set up a scheduled task to prune logs older than 30-90 days
3. **Export for archival**: Periodically export logs to CSV/JSON for long-term storage
4. **Filter wisely**: Use specific filters (account, operation_type) to improve query performance
5. **Monitor statistics**: Check `/api/logs/stats` regularly to spot issues early

## Performance

- **Indexed queries**: Common filters (level, source, account, operation_type, timestamp) use indexes
- **WAL mode**: Better concurrent write performance
- **Pagination**: Avoid loading too many logs at once
- **Thread-safe**: Can be safely used from multiple threads/workers

## Migration Notes

- **Backward compatible**: Existing code continues to work without changes
- **Account tracking**: Pass `account` parameter to `CoreService` constructor for proper log attribution
- **Shared repository**: All service instances share the same log database
- **No breaking changes**: Console output and callbacks still work as before

## Future Enhancements

- WebSocket support for real-time log streaming
- Log rotation by size
- Compression for archived logs
- Advanced filters (regex, compound conditions)
- Dashboard for log visualization

## Documentation

- [Full API Documentation](wp/LOGGING_API.md)
- [WebUI Development Guide](wp/WEBUI_DEV_GUIDE.md)
- [Architecture Overview](wp/3.md)
