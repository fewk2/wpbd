# Stage 0: Architecture & Configuration

## Overview

This document defines the fundamental architecture and configuration patterns for the Baidu Netdisk automation backend. All development should reference this as the source of truth for account management, authentication, and API structure.

## Account Configuration

### Environment Variables

The API server requires the following environment variables:

#### Required Variables

- **`ACCOUNT_<NAME>_COOKIE`**: Cookie string for each account (NAME should be uppercase)
  - Example: `ACCOUNT_MAIN_COOKIE="BDUSS=..."`
  - The cookie must contain at least `BDUSS=` parameter
  - Multiple accounts can be configured with different names

OR

- **`ACCOUNT_<NAME>_COOKIE_FILE`**: Path to a file containing the cookie
  - Example: `ACCOUNT_MAIN_COOKIE_FILE="/path/to/main_cookie.txt"`
  - The file should contain only the cookie string

#### Optional Variables

- **`API_SECRET_KEY`**: Secret key for API authentication (default: `"default_insecure_key"`)
  - Strongly recommended to set this for production deployments
  - Used in the `X-API-Key` header for all authenticated requests

- **`DEFAULT_ACCOUNT`**: Default account name to use when not specified (default: `"main"` or first account)
  - Example: `DEFAULT_ACCOUNT="main"`

- **`HOST`**: Server host address (default: `"0.0.0.0"`)
- **`PORT`**: Server port (default: `5000`)

### Example `.env` File

```env
# API Authentication
API_SECRET_KEY=your-super-secret-key-here

# Account Configuration
ACCOUNT_MAIN_COOKIE="BDUSS=...; STOKEN=...; ..."
ACCOUNT_BACKUP_COOKIE="BDUSS=...; STOKEN=...; ..."

# Default account (optional, defaults to 'main' if it exists)
DEFAULT_ACCOUNT=main

# Server Configuration
HOST=0.0.0.0
PORT=5000
```

### Cookie Persistence

Cookies are automatically persisted to disk in:
- `$APPDATA/BaiduPanTool/cookies/<account>.txt` (Windows)
- `~/BaiduPanTool/cookies/<account>.txt` (Linux/Mac)

When an account is loaded, the system checks for persisted cookies if not provided via environment variable.

## API Authentication

### Authentication Flow

All sensitive endpoints require two pieces of information:

1. **API Key**: Passed via `X-API-Key` header
2. **Account**: Passed via request body, query parameter, or defaults to `DEFAULT_ACCOUNT`

### Endpoint Patterns

#### Authenticated Endpoints (Most Common)

Endpoints using `@require_auth_and_account` decorator:

```python
@app.route('/api/transfer/start', methods=['POST'])
@require_auth_and_account
def start_transfer(service):
    # service is automatically injected
    success, error_msg = service.start_transfer()
    ...
```

**Request Format:**
```bash
curl -X POST http://localhost:5000/api/transfer/start \
  -H "X-API-Key: your-secret-key" \
  -H "Content-Type: application/json" \
  -d '{"account": "main"}'
```

Account can be specified in:
- JSON body: `{"account": "main"}`
- Query parameter: `?account=main`
- Form data: `account=main`

If not specified, the default account is used.

#### Health Check (Unauthenticated)

```bash
curl http://localhost:5000/api/health
```

Response includes:
```json
{
  "status": "ok",
  "message": "BaiduPan API服务运行正常",
  "accounts": ["main", "backup"],
  "default_account": "main"
}
```

## Service Registry

The API server maintains a global registry of `CoreService` instances:

```python
services: Dict[str, CoreService] = {}
```

- **Key**: Account name (lowercase)
- **Value**: Initialized and logged-in `CoreService` instance

Services are created lazily on first request and cached for subsequent requests.

### Service Lifecycle

1. **Configuration Loading**: At startup, `load_accounts_config()` validates environment variables
2. **Service Creation**: When an endpoint is called, `get_service(account)` creates/retrieves the service
3. **Login**: The service automatically attempts login with the configured cookie
4. **Caching**: Successfully logged-in services are cached in the global registry

## Error Handling

### Configuration Errors

`AccountConfigError` is raised for:
- Missing required environment variables
- Empty or invalid cookies
- Unknown account references
- File-based cookies that don't exist

These errors are caught at startup and cause the server to exit with status code 1.

### Runtime Errors

Authentication failures return:
- **401 Unauthorized**: Invalid API key, unknown account, or login failure
- **400 Bad Request**: Missing required parameters

Example:
```json
{
  "success": false,
  "error": "Account not found or login failed: main"
}
```

## Decorator Usage

### `@require_auth_and_account`

Standard decorator for most endpoints:

```python
@app.route('/api/resource', methods=['POST'])
@require_auth_and_account
def my_endpoint(service):
    # service: CoreService instance
    # g.account: resolved account name
    # g.service: same as service parameter
    ...
```

### `@require_auth_and_account(require_service=False)`

For endpoints that only need to validate the account without creating a service:

```python
@app.route('/api/login', methods=['POST'])
@require_auth_and_account(require_service=False)
def login():
    account = g.account
    # manually get service or perform other operations
    ...
```

## Multi-Account Support

The system fully supports multiple accounts:

1. Each account has its own cookie configuration
2. Each account gets its own `CoreService` instance
3. Endpoints can specify which account to use via `account` parameter
4. Default account is used when not specified

### Account Naming Convention

- Environment variable: `ACCOUNT_<NAME>_COOKIE` (NAME is uppercase)
- Internal representation: lowercase (e.g., `"main"`, `"backup"`)
- Account names are case-insensitive in API requests

## Legacy Compatibility

### `/api/login` Endpoint (Deprecated)

Still supported for backward compatibility but not recommended:

```bash
curl -X POST http://localhost:5000/api/login \
  -H "X-API-Key: your-secret-key" \
  -H "Content-Type: application/json" \
  -d '{"account": "main", "cookie": "BDUSS=..."}'
```

**Recommended approach**: Configure cookies via environment variables instead.

## Testing

Run the account configuration tests:

```bash
python -m unittest tests.test_account_config -v
```

The test suite covers:
- Account loading from environment variables
- Default account selection
- API key validation
- Unknown account rejection
- Service injection via decorator

## Migration Notes

### From Legacy Single-Account Setup

If you previously used a single `BAIDU_COOKIE` environment variable:

1. Rename to `ACCOUNT_MAIN_COOKIE="<your-cookie>"`
2. Set `DEFAULT_ACCOUNT=main`
3. Update API calls to include `X-API-Key` header

### Adding Additional Accounts

1. Add `ACCOUNT_<NAME>_COOKIE="..."` for each account
2. Specify the account in API requests: `{"account": "name"}`
3. Or use query parameter: `?account=name`

## Summary

- **All accounts** must be configured via environment variables
- **All sensitive endpoints** require API key authentication
- **Service instances** are managed by the global registry
- **Account parameter** can be passed in multiple ways (body, query, form)
- **Default account** is used when not specified
- **Tests** must pass before deployment
