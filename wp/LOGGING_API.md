# Logging Backend API Documentation

## Overview

The logging backend provides structured log storage and querying capabilities for the Baidu Netdisk automation system. All logs are persisted in a SQLite database and can be queried with rich filtering, pagination, and export options.

## Log Structure

Each log entry contains:

- **id**: Unique log ID (auto-incremented)
- **timestamp**: ISO format timestamp (UTC)
- **level**: Log level (INFO, WARNING, ERROR, DEBUG, SUCCESS)
- **source**: Log source (core_service, adapter, transfer_worker, share_worker, api, recursive)
- **account**: Account name associated with the operation
- **operation_type**: Type of operation (transfer, share, recursive, login, list_dir, etc.)
- **message**: Human-readable log message
- **context**: JSON object with additional context (task details, error codes, etc.)
- **session_tag**: Session identifier for grouping related operations

## API Endpoints

All endpoints require authentication via the `X-API-Key` header.

### 1. Query Logs

**Endpoint**: `GET /api/logs/query`

Query logs with flexible filtering, pagination, and tail mode support.

**Query Parameters**:
- `level`: Filter by log level(s). Supports multiple levels comma-separated (e.g., `INFO,ERROR`)
- `source`: Filter by log source (e.g., `core_service`, `transfer_worker`)
- `keyword`: Search keyword in message or context
- `start_time`: Filter logs after this time (ISO format)
- `end_time`: Filter logs before this time (ISO format)
- `operation_type`: Filter by operation type (e.g., `transfer`, `share`)
- `account`: Filter by account name
- `session_tag`: Filter by session tag
- `tail_token`: Tail mode - return only logs with ID > tail_token
- `page`: Page number (default: 1)
- `page_size`: Number of logs per page (default: 100, max: 500)
- `format`: Response format (`json` or `csv`, default: json)

**Response Example (JSON)**:
```json
{
  "success": true,
  "data": {
    "logs": [
      {
        "id": 123,
        "timestamp": "2024-01-15T10:30:00",
        "level": "INFO",
        "source": "core_service",
        "account": "main",
        "operation_type": "transfer",
        "message": "转存任务已启动",
        "context": {
          "task_count": 10
        },
        "session_tag": "20240115_103000"
      }
    ],
    "pagination": {
      "page": 1,
      "page_size": 100,
      "total": 150,
      "has_more": true
    },
    "stats": {
      "INFO": 100,
      "ERROR": 30,
      "SUCCESS": 20
    },
    "tail_token": 150
  }
}
```

**CSV Response**:
When `format=csv`, returns a CSV file with headers:
```
id,timestamp,level,source,account,operation_type,message,context,session_tag
```

### 2. Export Logs

**Endpoint**: `GET /api/logs/export`

Export all matching logs (no pagination limit).

**Query Parameters**: Same as `/api/logs/query` (except `page` and `page_size`)
- `format`: Export format (`json` or `csv`, default: json)

**Response**: Returns the exported file directly with appropriate Content-Type and Content-Disposition headers.

### 3. Get Log Statistics

**Endpoint**: `GET /api/logs/stats`

Get aggregated statistics about logs.

**Response Example**:
```json
{
  "success": true,
  "data": {
    "total": 1500,
    "by_level": {
      "INFO": 800,
      "ERROR": 200,
      "SUCCESS": 400,
      "WARNING": 100
    },
    "by_operation": {
      "transfer": 600,
      "share": 500,
      "login": 50,
      "recursive": 350
    },
    "latest_timestamp": "2024-01-15T15:45:00"
  }
}
```

### 4. Clear Logs

**Endpoint**: `POST /api/logs/clear`

Clear all logs from the database.

**Response Example**:
```json
{
  "success": true,
  "message": "日志已清空"
}
```

### 5. Prune Old Logs

**Endpoint**: `POST /api/logs/prune`

Remove logs older than a specified number of days.

**Request Body (JSON)**:
```json
{
  "days": 30
}
```

**Response Example**:
```json
{
  "success": true,
  "message": "已删除 350 条旧日志",
  "deleted_count": 350
}
```

## Usage Examples

### Query Error Logs

```bash
curl -H "X-API-Key: your_secret_key" \
  "http://localhost:5000/api/logs/query?level=ERROR&account=main"
```

### Search Logs by Keyword

```bash
curl -H "X-API-Key: your_secret_key" \
  "http://localhost:5000/api/logs/query?keyword=失败&page=1&page_size=50"
```

### Export Transfer Logs as CSV

```bash
curl -H "X-API-Key: your_secret_key" \
  "http://localhost:5000/api/logs/export?operation_type=transfer&format=csv" \
  -o transfer_logs.csv
```

### Tail Mode (Incremental Polling)

```bash
# Initial query to get tail_token
curl -H "X-API-Key: your_secret_key" \
  "http://localhost:5000/api/logs/query?page_size=10" | jq '.data.tail_token'

# Later, fetch only new logs
curl -H "X-API-Key: your_secret_key" \
  "http://localhost:5000/api/logs/query?tail_token=150"
```

### Filter by Time Range

```bash
curl -H "X-API-Key: your_secret_key" \
  "http://localhost:5000/api/logs/query?start_time=2024-01-15T00:00:00&end_time=2024-01-15T23:59:59"
```

### Multiple Level Filter

```bash
curl -H "X-API-Key: your_secret_key" \
  "http://localhost:5000/api/logs/query?level=ERROR,WARNING"
```

## Integration with CoreService

The `CoreService` class automatically logs all operations to the database. Enhanced logging methods:

```python
from wp.core_service import CoreService

service = CoreService(cookie, config, account='main')

# Basic logging
service.log('Operation completed', level='INFO', operation_type='transfer')

# Convenience methods
service.log_transfer('转存任务开始', context={'task_count': 10})
service.log_share('分享完成', context={'share_link': 'https://...'})
service.log_recursive('遍历目录', context={'path': '/data'})
```

## Log Levels

- **DEBUG**: Detailed debugging information
- **INFO**: General informational messages
- **SUCCESS**: Successful operation completion (✅, 🎉)
- **WARNING**: Warning messages (⚠)
- **ERROR**: Error conditions (❌, 失败, 异常)

The system automatically infers log levels from message content if not explicitly specified.

## Persistence and Process Restart

All logs are stored in an SQLite database (`{APPDATA}/BaiduPanTool/logs.db`). Logs persist across process restarts and can be queried at any time.

## Performance Considerations

- The database uses indexes on commonly-filtered columns (level, source, account, operation_type, timestamp) for fast queries
- WAL mode is enabled for better concurrent write performance
- Use pagination to avoid loading too many logs at once
- Use tail mode for real-time log monitoring instead of polling all logs

## Best Practices

1. **Use tail mode for monitoring**: Clients should store the `tail_token` and use it for incremental polling
2. **Regular pruning**: Set up a scheduled task to prune logs older than 30-90 days
3. **Export for archival**: Periodically export logs to CSV/JSON for long-term storage
4. **Filter wisely**: Use specific filters (account, operation_type) to reduce query time
5. **Monitor statistics**: Check `/api/logs/stats` to get a quick overview of system health

## Error Handling

All endpoints return a JSON response with `success: false` in case of errors:

```json
{
  "success": false,
  "error": "查询日志失败: <error details>"
}
```

Common HTTP status codes:
- `200`: Success
- `401`: Unauthorized (missing or invalid API key)
- `500`: Internal server error
