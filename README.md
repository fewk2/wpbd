# 百度网盘批量工具 (Baidu Netdisk Automation Backend)

Python-based backend for automating Baidu Netdisk workflows with multi-account support, batch transfer/share operations, and RESTful API.

## Features

- **Multi-Account Support**: Configure multiple Baidu accounts via environment variables
- **Batch Operations**: Transfer and share files in batch with CSV import support
- **RESTful API**: Flask-based API server for headless operation
- **Throttling & Safety**: Built-in rate limiting and retry mechanisms to protect accounts
- **Recursive Operations**: Support for recursive directory scanning and selective file operations
- **Persistent Sessions**: Cookie-based authentication with automatic persistence

## Quick Start

### Prerequisites

- Python 3.8+
- Virtual environment (recommended)

### Installation

```bash
# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies (if requirements.txt exists)
pip install flask flask-cors python-dotenv
```

### Configuration

Create a `.env` file in the project root:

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

See [STAGE_0_ARCHITECTURE.md](STAGE_0_ARCHITECTURE.md) for detailed configuration documentation.

### Running the Server

```bash
cd wp
python api_server.py
```

The server will start on `http://0.0.0.0:5000` (or configured HOST/PORT).

### Testing

Run the account configuration tests:

```bash
PYTHONPATH=/home/engine/project/wp python -m unittest tests.test_account_config -v
```

Or simply:

```bash
cd wp && python -m unittest discover -s ../tests -v
```

## Architecture

The project follows a three-layer architecture:

1. **Adapter Layer** (`baidu_pan_adapter.py`): HTTP/web interaction with Baidu Netdisk
2. **Business Layer** (`core_service.py`): Queue management, throttling, worker threads
3. **API Layer** (`api_server.py`): Flask REST API with multi-account authentication

## API Examples

### Health Check

```bash
curl http://localhost:5000/api/health
```

### Start Transfer (with authentication)

```bash
curl -X POST http://localhost:5000/api/transfer/start \
  -H "X-API-Key: your-secret-key" \
  -H "Content-Type: application/json" \
  -d '{"account": "main"}'
```

### Add Transfer Task

```bash
curl -X POST http://localhost:5000/api/transfer/add \
  -H "X-API-Key: your-secret-key" \
  -H "Content-Type: application/json" \
  -d '{
    "account": "main",
    "share_link": "https://pan.baidu.com/s/xxx",
    "share_password": "abc",
    "target_path": "/downloads"
  }'
```

### Get Transfer Status

```bash
curl http://localhost:5000/api/transfer/status?account=main \
  -H "X-API-Key: your-secret-key"
```

## Documentation

- [STAGE_0_ARCHITECTURE.md](STAGE_0_ARCHITECTURE.md) - Architecture and configuration reference
- [wp/WEBUI_DEV_GUIDE.md](wp/WEBUI_DEV_GUIDE.md) - WebUI development guide
- [wp/3.md](wp/3.md) - Technical specification for batch operations

## Project Structure

```
.
├── wp/
│   ├── api_server.py          # Flask API server (multi-account)
│   ├── core_service.py        # Business logic layer
│   ├── baidu_pan_adapter.py   # Baidu Netdisk adapter
│   ├── 3.md                   # Technical specification
│   └── WEBUI_DEV_GUIDE.md     # WebUI development guide
├── tests/
│   └── test_account_config.py # Account configuration tests
├── STAGE_0_ARCHITECTURE.md    # Architecture documentation
├── README.md                  # This file
└── .env                       # Environment configuration (create this)
```

## Security Notes

- **Never commit `.env` files** to version control
- **Always set a strong `API_SECRET_KEY`** in production
- **Cookies contain sensitive authentication data** - keep them secure
- **Cookies are persisted** in `~/BaiduPanTool/cookies/` by default

## License

[Add your license here]

## Contributing

[Add contribution guidelines here]
