# 百度网盘批量工具 - Stage-0 架构白盒图

## 文档概述

本文档提供百度网盘批量工具的 **Stage-0 架构白盒视图**，详细阐述当前系统的三层架构设计、组件职责边界、线程模型、数据流向及持久化策略。本文档作为后续阶段（Stage 1+）架构演进的基础参考。

**相关文档**:
- [3.md](../../wp/3.md) - 功能需求与技术规范
- [WEBUI_DEV_GUIDE.md](../../wp/WEBUI_DEV_GUIDE.md) - WebUI/GUI 开发指南

**版本**: Stage-0  
**创建日期**: 2024  
**维护者**: 项目团队

---

## 1. 架构概览

### 1.1 核心设计原则

系统遵循严格的 **三层分离架构**，确保业务逻辑与展示层、网络交互层的解耦：

1. **适配器层（Adapter Layer）** - 网络协议与百度网盘 Web API 交互
2. **业务核心层（Core Service Layer）** - 任务队列、工作线程、节流策略、错误处理
3. **接口展示层（API/UI Layer）** - HTTP API、GUI/WebUI（作为业务核心的"壳"）

**关键约束**:
- GUI/WebUI **禁止** 直接调用适配器或实现业务逻辑
- 所有业务规则集中在 `CoreService`
- 适配器层对百度网盘接口变化封装隔离

### 1.2 系统架构图（Mermaid）

```mermaid
graph TB
    subgraph "接口展示层 (API/UI Layer)"
        API[Flask API Server<br/>api_server.py]
        WebUI[WebUI<br/>浏览器/前端]
        GUI[PyQt GUI<br/>桌面应用]
    end

    subgraph "业务核心层 (Core Service Layer)"
        CS[CoreService<br/>core_service.py]
        TQ[转存队列<br/>transfer_queue]
        SQ[分享队列<br/>share_queue]
        
        subgraph "工作线程"
            TW[TransferWorker<br/>转存工作线程]
            SW[ShareWorker<br/>分享工作线程]
        end
        
        TH[Throttler<br/>节流控制器]
        
        CS --> TQ
        CS --> SQ
        CS --> TW
        CS --> SW
        CS --> TH
        TW --> TQ
        SW --> SQ
        TW --> TH
        SW --> TH
    end

    subgraph "适配器层 (Adapter Layer)"
        BPA[BaiduPanAdapter<br/>baidu_pan_adapter.py]
        HTTP[HTTP Client<br/>requests.Session]
        RETRY[重试装饰器<br/>simple_retry]
        
        BPA --> HTTP
        BPA --> RETRY
    end

    subgraph "外部系统"
        BAIDU[百度网盘 Web API<br/>pan.baidu.com]
    end

    subgraph "持久化存储"
        CONFIG[配置文件<br/>settings.json]
        COOKIE[Cookie 文件<br/>cookie.txt]
        ENV[环境变量<br/>.env]
    end

    API --> CS
    WebUI --> API
    GUI --> API
    
    CS --> BPA
    TW --> BPA
    SW --> BPA
    
    BPA --> BAIDU
    
    API --> CONFIG
    API --> COOKIE
    API --> ENV
    CS --> CONFIG

    style CS fill:#e1f5ff,stroke:#01579b,stroke-width:3px
    style BPA fill:#fff3e0,stroke:#e65100,stroke-width:3px
    style API fill:#f3e5f5,stroke:#4a148c,stroke-width:3px
    style TW fill:#e8f5e9,stroke:#1b5e20,stroke-width:2px
    style SW fill:#e8f5e9,stroke:#1b5e20,stroke-width:2px
```

---

## 2. 三层架构详解

### 2.1 适配器层（Adapter Layer）

**文件**: `wp/baidu_pan_adapter.py`  
**职责**: 与百度网盘 Web 接口交互，封装所有 HTTP 请求、Cookie 管理、HTML 解析、错误码映射

#### 2.1.1 核心类与接口

```python
class BaiduPanAdapter:
    """百度网盘适配器 - 基于 requests 库的独立实现"""
    
    # 初始化与认证
    def init(cookie: str, trust_env: bool = False) -> bool
    
    # 目录与文件操作
    def list_dir(path: str, page: int = 1, num: int = 1000) -> Union[List[Dict], int]
    def create_dir(path: str) -> int
    def delete(fs_id: int) -> int
    def rename(fs_id: int, new_name: str) -> int
    def move(fs_id: int, dest_path: str) -> int
    def copy(fs_id: int, dest_path: str) -> int
    
    # 分享与转存
    def create_share(fs_id: int, expiry: int = 7, password: str = '') -> Union[str, int]
    def transfer(share_url: str, password: str, target_path: str) -> int
    
    # 内部方法（仅供适配器内部使用）
    def _get_bdstoken() -> Union[str, int]
    def _verify_pass_code(share_url: str, password: str) -> Union[str, int]
    def _get_transfer_params(share_url: str) -> str
    def _do_transfer(...) -> int
```

#### 2.1.2 关键特性

1. **完全独立**: 仅依赖 `requests` 库，不依赖百度官方 SDK
2. **基于网页模拟**: 所有操作模拟浏览器行为（HTTP + Cookie + HTML 解析）
3. **错误码映射**: 统一错误码表（`ERROR_CODES`），将百度返回的错误码映射为可读消息
4. **自动重试**: 使用 `@simple_retry` 装饰器，网络异常时自动重试 3 次
5. **Session 复用**: 使用 `requests.Session()` 保持连接池
6. **无状态 HTTP**: 每个方法独立完成一次操作，不维护复杂状态

#### 2.1.3 重要常量

```python
ERROR_CODES = {
    -1: '链接错误，链接失效或缺少提取码',
    -4: '转存失败，无效登录',
    -6: '转存失败，请用浏览器无痕模式获取 Cookie',
    -8: '转存失败，目录中已有同名文件',
    -10: '转存失败，容量不足',
    -62: '转存失败，链接访问次数过多',
    0: '成功',
    # ... 其他错误码
}

EXPIRY_MAP = {
    1: 1,    # 1天
    7: 7,    # 7天
    30: 30,  # 30天
    0: 0     # 永久
}
```

#### 2.1.4 技术债务与风险

- ⚠️ **依赖百度网页结构**: 百度修改 HTML 结构或接口参数会导致解析失败
- ⚠️ **无官方 API**: 不受百度官方支持，可能触发风控限制
- ⚠️ **Cookie 时效性**: Cookie 过期需要用户手动更新
- ⚠️ **正则表达式解析**: 使用正则表达式从 HTML 提取参数，脆弱性高

---

### 2.2 业务核心层（Core Service Layer）

**文件**: `wp/core_service.py`  
**职责**: 任务队列管理、工作线程调度、节流策略、错误分类、会话标识

#### 2.2.1 核心类结构

```python
class CoreService:
    """核心业务服务 - 管理转存和分享队列"""
    
    def __init__(cookie: str = None, config: Dict[str, Any] = None)
    
    # 登录
    def login(cookie: str) -> Tuple[bool, str]
    
    # 转存任务管理
    def add_transfer_tasks_from_csv(csv_data: List[Dict], default_target_path: str) -> int
    def add_transfer_task(share_link: str, share_password: str, target_path: str) -> bool
    def start_transfer() -> Tuple[bool, str]
    def pause_transfer()
    def resume_transfer()
    def stop_transfer()
    def get_transfer_status() -> Dict[str, Any]
    
    # 分享任务管理
    def add_share_tasks_from_path(path: str, expiry: int, password: str, recursive: bool) -> int
    def start_share() -> Tuple[bool, str]
    def pause_share()
    def resume_share()
    def stop_share()
    def get_share_status() -> Dict[str, Any]
    def get_share_results(only_current_session: bool = True) -> List[Dict[str, str]]
    
    # 内部属性
    adapter: BaiduPanAdapter
    throttler: Throttler
    transfer_queue: List[Dict[str, Any]]
    share_queue: List[Dict[str, Any]]
    transfer_worker: Optional[TransferWorker]
    share_worker: Optional[ShareWorker]
    session_tag: str  # 会话标识，每次导入/添加任务时生成
```

#### 2.2.2 队列结构

**转存队列（transfer_queue）** - 每个任务字典包含：

```python
{
    'title': str,              # 任务标题（可为空）
    'share_link': str,         # 分享链接
    'share_password': str,     # 提取码
    'target_path': str,        # 转存目标路径
    'status': str,             # pending|running|completed|failed|skipped
    'created_at': str,         # 创建时间
    'session_tag': str,        # 会话标识
    'retry_count': int,        # 重试次数
    'error_message': str,      # 错误信息
    'filename': str            # 转存后的文件名（用于后续分享时标题匹配）
}
```

**分享队列（share_queue）** - 每个任务字典包含：

```python
{
    'title': str,              # 分享标题
    'file_info': {             # 文件/目录信息
        'fs_id': int,          # 百度网盘文件 ID
        'name': str,           # 文件名
        'path': str            # 完整路径
    },
    'status': str,             # pending|running|completed|failed|skipped
    'created_at': str,         # 创建时间
    'session_tag': str,        # 会话标识
    'share_link': str,         # 分享链接（完成后填充）
    'share_password': str,     # 提取码（完成后填充）
    'error_message': str,      # 错误信息
    'expiry': int,             # 有效期（天）
    'password_mode': str       # fixed|random|none
}
```

#### 2.2.3 工作线程模型

##### TransferWorker（转存工作线程）

```python
class TransferWorker(threading.Thread):
    """转存任务工作线程 - 单线程顺序执行"""
    
    def run():
        while is_running:
            # 1. 查找 pending 状态的任务
            # 2. 更新状态为 running
            # 3. 调用 throttler.tick() 执行节流
            # 4. 调用 adapter.transfer()
            # 5. 根据结果更新状态：
            #    - errno == 0 → completed
            #    - errno in SKIP_ON_ERRORS → skipped（不计入失败）
            #    - 其他 → failed（计入 throttler 连续失败）
            # 6. 回调 on_progress/on_completed/on_failed
```

**关键行为**:
- **单线程顺序执行**: 同一时间只处理一个任务，避免并发风险
- **可暂停/恢复**: 通过 `is_paused` 标志控制
- **错误分类**: 区分"可跳过错误"和"需重试错误"

##### ShareWorker（分享工作线程）

```python
class ShareWorker(threading.Thread):
    """分享任务工作线程 - 单线程顺序执行"""
    
    def run():
        while is_running:
            # 1. 查找 pending 状态的任务
            # 2. 更新状态为 running
            # 3. 根据 password_mode 生成密码（fixed/random/none）
            # 4. 调用 throttler.tick() 执行节流
            # 5. 调用 adapter.create_share()
            # 6. 根据结果更新状态
            # 7. 回调 on_progress/on_completed/on_failed
```

**线程同步**:
- 使用 `threading.Lock` 保护队列访问（`_queue_lock`）
- 使用 `threading.Lock` 保护状态切换（`_state_lock`）

#### 2.2.4 节流策略（Throttler）

```python
class Throttler:
    """API 调用节流控制器 - 保护账号免受风控"""
    
    # 配置参数（从 settings.json 加载）
    jitter_min: int          # 随机延迟下限（毫秒）
    jitter_max: int          # 随机延迟上限（毫秒）
    ops_per_window: int      # 时间窗口内最大操作数
    window_sec: int          # 时间窗口大小（秒）
    window_rest_sec: int     # 窗口满后休息时长（秒）
    max_consec_fail: int     # 最大连续失败次数
    pause_sec_on_failure: int  # 失败暂停时长（秒）
    cooldown_on_62: int      # errno -62 特殊冷却时长（秒）
    
    def tick():
        """每次操作前调用 - 执行节流逻辑"""
        # 1. 检查时间窗口是否超出
        # 2. 检查操作数是否达到上限 → 休息
        # 3. 添加随机延迟（模拟人类操作）
        # 4. 操作计数 +1
    
    def on_success():
        """操作成功 - 重置连续失败计数"""
    
    def on_failure(errno: int):
        """操作失败 - 增加失败计数，触发暂停"""
        # 1. 连续失败计数 +1
        # 2. errno == -62 → 特殊冷却
        # 3. 连续失败超限 → 暂停并重置计数
```

**默认配置**:
```json
{
    "throttle": {
        "jitter_ms_min": 500,
        "jitter_ms_max": 1500,
        "ops_per_window": 50,
        "window_sec": 60,
        "window_rest_sec": 20,
        "max_consecutive_failures": 5,
        "pause_sec_on_failure": 60,
        "cooldown_on_errno_-62_sec": 120
    }
}
```

**节流策略说明**:
1. **随机延迟**: 每次操作前随机等待 0.5~1.5 秒，避免机器行为特征
2. **时间窗口限流**: 60 秒内最多 50 次操作，超出后休息 20 秒
3. **连续失败暂停**: 连续失败 5 次后暂停 60 秒，避免持续触发风控
4. **特殊错误码**: errno -62（访问频繁）触发 120 秒冷却

#### 2.2.5 错误跳过策略

```python
SKIP_ON_ERRORS = {
    -1,   # 链接错误，链接失效或缺少提取码
    -62,  # 转存失败，链接访问次数过多
    -4,   # 转存失败，无效登录
    -8,   # 转存失败，目录中已有同名文件
    -10,  # 转存失败，容量不足
    2,    # 分享失败，参数错误
}
```

**跳过逻辑**:
- 遇到上述错误码时，任务状态设置为 `skipped`
- **不计入** `throttler.consec_fail`，避免触发全局暂停
- 适用于"明确无法恢复"的错误（如链接失效、容量不足）

#### 2.2.6 会话管理（Session Tag）

```python
self.session_tag = datetime.now().strftime('%Y%m%d_%H%M%S')
```

**用途**:
- 每次导入转存任务或添加分享任务时生成新的 `session_tag`
- 用于区分不同批次的任务
- `get_share_results(only_current_session=True)` 可仅返回当前会话的结果

#### 2.2.7 标题映射机制

**问题**: CSV 导入时的"标题"字段需要关联到转存后的文件，以便分享时使用有意义的标题

**解决方案**:
1. 转存成功后，提取文件名并保存到 `transfer_queue[i]['filename']`
2. 添加分享任务时，遍历已完成的转存任务，建立 `filename → title` 映射
3. 分享时，通过文件名精确匹配对应的标题

```python
# 建立映射
title_map = {}
for task in self.transfer_queue:
    if task['status'] == 'completed':
        filename = task.get('filename', '')
        title = task.get('title', '')
        if filename and title:
            title_map[filename] = title

# 匹配标题
if file_name in title_map:
    title = title_map[file_name]  # 使用 CSV 中的标题
else:
    title = remove_file_extension(file_name)  # 使用文件名（去扩展名）
```

#### 2.2.8 技术债务与风险

- ⚠️ **无持久化**: 队列数据仅存在于内存，服务重启后丢失
- ⚠️ **无并发控制**: 单个 `CoreService` 实例只支持一个转存线程和一个分享线程
- ⚠️ **账号隔离不完整**: 多账户模式下，如果账户 A 和 B 同时操作，可能共享 `Throttler` 状态
- ⚠️ **Session Tag 简单**: 仅基于时间戳，无法处理并发导入场景
- ⚠️ **标题映射脆弱**: 依赖文件名精确匹配，文件名冲突时可能映射错误

---

### 2.3 接口展示层（API/UI Layer）

**文件**: `wp/api_server.py`  
**职责**: HTTP API 服务、多账户管理、API Key 认证、请求路由

#### 2.3.1 Flask 应用结构

```python
app = Flask(__name__)
CORS(app)  # 允许跨域

# 全局变量
services: Dict[str, CoreService] = {}  # 账户名 → CoreService 实例
current_account: str = None
config: Dict[str, Any] = {}
api_secret_key: str = None
accounts: Dict[str, str] = {}  # 账户名 → Cookie
```

#### 2.3.2 多账户管理

**环境变量配置**:
```bash
# .env 文件
API_SECRET_KEY=your_secret_key
DEFAULT_ACCOUNT=main

ACCOUNT_MAIN_COOKIE=BAIDUID=xxx;STOKEN=yyy;...
ACCOUNT_BACKUP_COOKIE=BAIDUID=zzz;STOKEN=www;...
```

**账户加载流程**:
```python
def load_accounts():
    """从环境变量加载所有账户"""
    for key, value in os.environ.items():
        if key.startswith('ACCOUNT_') and key.endswith('_COOKIE'):
            account_name = key[8:-7].lower()  # 提取账户名
            accounts[account_name] = value
```

**服务实例管理**:
```python
def get_service(account: str = None) -> CoreService:
    """获取或创建指定账户的服务实例"""
    if not account:
        account = os.getenv('DEFAULT_ACCOUNT', 'main')
    
    # 如果该账户的服务已存在且已登录，直接返回
    if account in services and services[account].adapter:
        return services[account]
    
    # 创建并登录服务实例
    service = CoreService(accounts[account], config)
    success, _ = service.login(accounts[account])
    
    if success:
        services[account] = service
        return service
    return None
```

**账号隔离设计**:
- 每个账户对应一个独立的 `CoreService` 实例
- 每个 `CoreService` 有独立的：
  - `BaiduPanAdapter`（独立 Cookie 和 Session）
  - `transfer_queue` 和 `share_queue`
  - `transfer_worker` 和 `share_worker`
  - `Throttler`（⚠️ 风险：不同账户的节流器独立，可能绕过全局限流）

#### 2.3.3 API 认证装饰器

```python
def require_auth_and_account(f):
    """装饰器：验证 API 密钥并获取账户服务"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # 1. 验证 API 密钥
        api_key = request.headers.get('X-API-Key')
        if not verify_api_key(api_key):
            return jsonify({'success': False, 'error': 'Invalid API key'}), 401
        
        # 2. 获取账户名（支持 JSON/Form/Query 三种方式）
        account = request.get_json().get('account') or \
                  request.form.get('account') or \
                  request.args.get('account')
        
        # 3. 获取服务实例
        service = get_service(account)
        if not service:
            return jsonify({'success': False, 'error': 'Account not found'}), 401
        
        # 4. 将服务实例传递给路由函数
        return f(service, *args, **kwargs)
    
    return decorated_function
```

#### 2.3.4 核心 API 端点

| 端点 | 方法 | 认证 | 功能 |
|------|------|------|------|
| `/api/health` | GET | ❌ | 健康检查，返回可用账户列表 |
| `/api/login` | POST | ❌ | 手动登录（兼容旧版本） |
| `/api/transfer/import` | POST | ✅ | 导入转存任务（CSV 或 JSON） |
| `/api/transfer/add` | POST | ❌ | 添加单个转存任务 |
| `/api/transfer/start` | POST | ✅ | 启动转存任务 |
| `/api/transfer/pause` | POST | ✅ | 暂停转存任务 |
| `/api/transfer/resume` | POST | ✅ | 恢复转存任务 |
| `/api/transfer/stop` | POST | ✅ | 停止转存任务 |
| `/api/transfer/status` | GET | ✅ | 获取转存状态 |
| `/api/share/add_from_path` | POST | ✅ | 从路径添加分享任务 |
| `/api/share/start` | POST | ✅ | 启动分享任务 |
| `/api/share/status` | GET | ✅ | 获取分享状态 |
| `/api/share/results` | GET | ✅ | 获取分享结果 |
| `/api/share/pause` | POST | ✅ | 暂停分享任务 |
| `/api/share/resume` | POST | ✅ | 恢复分享任务 |
| `/api/share/stop` | POST | ✅ | 停止分享任务 |
| `/api/share/clear_old` | POST | ✅ | 清理旧会话任务 |
| `/api/process_single` | POST | ✅ | 单条处理（转存+分享） |

#### 2.3.5 API 响应格式

**成功响应**:
```json
{
    "success": true,
    "data": { ... },
    "message": "操作成功"
}
```

**失败响应**:
```json
{
    "success": false,
    "error": "错误描述",
    "errno": -1
}
```

#### 2.3.6 技术债务与风险

- ⚠️ **响应格式不统一**: 部分接口返回 `message`，部分返回 `data`，缺乏标准化
- ⚠️ **多账户限流不协调**: 每个账户独立节流，无法防止多账户并发操作触发全局风控
- ⚠️ **无请求速率限制**: API 层没有实现请求速率限制，完全依赖业务层 `Throttler`
- ⚠️ **错误码映射缺失**: 部分接口返回的 `errno` 未映射为可读错误消息
- ⚠️ **无日志聚合**: 每个 `CoreService` 的日志独立，缺乏全局日志查询能力
- ⚠️ **WebSocket 缺失**: 无法实时推送任务状态变化，前端需轮询

---

## 3. 数据流分析

### 3.1 转存操作完整流程

```mermaid
sequenceDiagram
    participant UI as WebUI/GUI
    participant API as Flask API
    participant CS as CoreService
    participant TW as TransferWorker
    participant TH as Throttler
    participant BPA as BaiduPanAdapter
    participant BAIDU as 百度网盘

    UI->>API: POST /api/transfer/import<br/>(CSV 数据)
    API->>CS: add_transfer_tasks_from_csv()
    CS->>CS: 生成 session_tag
    CS->>CS: 构造 transfer_queue 任务
    CS-->>API: 返回任务数量
    API-->>UI: {"success": true, "count": 10}

    UI->>API: POST /api/transfer/start
    API->>CS: start_transfer()
    CS->>TW: 创建并启动 TransferWorker 线程
    CS-->>API: {"success": true}
    API-->>UI: 启动成功

    loop 处理每个 pending 任务
        TW->>TW: 查找 pending 任务
        TW->>TW: 更新状态为 running
        TW->>TH: tick() - 执行节流
        TH->>TH: 检查时间窗口和操作数
        TH->>TH: 随机延迟 0.5~1.5 秒
        
        TW->>BPA: transfer(url, password, target_path)
        BPA->>BPA: normalize_link() - 规范化链接
        BPA->>BPA: parse_url_and_code() - 解析链接和提取码
        
        alt 需要验证提取码
            BPA->>BAIDU: POST /share/verify (提取码)
            BAIDU-->>BPA: {"errno": 0, "randsk": "xxx"}
            BPA->>BPA: update_cookie() - 添加 BDCLND
        end
        
        BPA->>BAIDU: GET /s/xxx (分享页面)
        BAIDU-->>BPA: HTML 源码
        BPA->>BPA: parse_response() - 提取 shareid/fs_id
        
        BPA->>BAIDU: POST /share/transfer (转存)
        BAIDU-->>BPA: {"errno": 0}
        
        alt errno == 0 (成功)
            BPA-->>TW: 返回 0
            TW->>TH: on_success() - 重置失败计数
            TW->>TW: 更新状态为 completed
        else errno in SKIP_ON_ERRORS (跳过)
            BPA-->>TW: 返回 errno
            TW->>TW: 更新状态为 skipped
            TW->>TW: 不调用 throttler.on_failure()
        else 其他错误 (失败)
            BPA-->>TW: 返回 errno
            TW->>TH: on_failure(errno)
            TH->>TH: 连续失败计数 +1
            TW->>TW: 更新状态为 failed
        end
    end

    UI->>API: GET /api/transfer/status (轮询)
    API->>CS: get_transfer_status()
    CS-->>API: {"total": 10, "completed": 8, ...}
    API-->>UI: 返回状态
```

**关键节点说明**:

1. **导入阶段**: 
   - CSV 数据解析在 API 层完成（支持 multipart/form-data 或 JSON）
   - `CoreService` 负责构造任务字典并添加到队列
   - 生成唯一的 `session_tag` 用于批次区分

2. **执行阶段**:
   - `TransferWorker` 单线程顺序处理，避免并发冲突
   - 每次操作前调用 `throttler.tick()` 执行节流逻辑
   - 适配器层处理所有 HTTP 交互和错误码映射

3. **错误处理**:
   - 错误分为三类：成功（completed）、跳过（skipped）、失败（failed）
   - 跳过错误不计入连续失败，避免误触全局暂停
   - 失败错误计入 `Throttler`，连续失败 5 次触发暂停

4. **状态查询**:
   - 前端通过轮询 `/api/transfer/status` 获取实时状态
   - 返回队列统计和完整任务列表

### 3.2 分享操作完整流程

```mermaid
sequenceDiagram
    participant UI as WebUI/GUI
    participant API as Flask API
    participant CS as CoreService
    participant SW as ShareWorker
    participant TH as Throttler
    participant BPA as BaiduPanAdapter
    participant BAIDU as 百度网盘

    UI->>API: POST /api/share/add_from_path<br/>{"path": "/", "recursive": true}
    API->>CS: add_share_tasks_from_path()
    
    alt recursive == true
        CS->>CS: _get_all_files_recursive()
        loop 递归遍历目录
            CS->>BPA: list_dir(path)
            BPA->>BAIDU: GET /api/list (目录列表)
            BAIDU-->>BPA: {"errno": 0, "list": [...]}
            BPA-->>CS: 返回文件列表
            CS->>CS: 递归进入子目录
        end
    else recursive == false
        CS->>BPA: list_dir(path)
        BPA-->>CS: 返回当前目录列表
    end
    
    CS->>CS: 建立 filename → title 映射
    CS->>CS: 构造 share_queue 任务
    CS-->>API: 返回任务数量
    API-->>UI: {"success": true, "count": 50}

    UI->>API: POST /api/share/start
    API->>CS: start_share()
    CS->>SW: 创建并启动 ShareWorker 线程
    CS-->>API: {"success": true}
    API-->>UI: 启动成功

    loop 处理每个 pending 任务
        SW->>SW: 查找 pending 任务
        SW->>SW: 更新状态为 running
        SW->>SW: 根据 password_mode 生成密码
        
        SW->>TH: tick() - 执行节流
        TH->>TH: 检查时间窗口和操作数
        TH->>TH: 随机延迟 0.5~1.5 秒
        
        SW->>BPA: create_share(fs_id, expiry, password)
        BPA->>BAIDU: POST /share/set (创建分享)
        BAIDU-->>BPA: {"errno": 0, "link": "xxx"}
        
        alt errno == 0 (成功)
            BPA-->>SW: 返回分享链接
            SW->>TH: on_success()
            SW->>SW: 更新状态为 completed<br/>保存 share_link 和 password
        else 失败
            BPA-->>SW: 返回 errno
            SW->>TH: on_failure(errno)
            SW->>SW: 更新状态为 failed
        end
    end

    UI->>API: GET /api/share/results
    API->>CS: get_share_results()
    CS->>CS: 遍历 share_queue (status=completed)
    CS->>CS: build_link_with_pwd() - 组合链接和密码
    CS-->>API: [{"title": "xxx", "link": "yyy?pwd=zz"}]
    API-->>UI: 返回结果列表
```

**关键节点说明**:

1. **任务添加**:
   - 支持普通模式（仅当前目录）和递归模式（遍历子目录）
   - 递归模式下，调用 `_get_all_files_recursive()` 深度优先遍历
   - 建立转存任务的标题映射（通过文件名匹配）

2. **密码生成**:
   - `password_mode=fixed`: 使用用户指定的固定密码
   - `password_mode=random`: 调用 `generate_random_password()` 生成 4 位随机码
   - `password_mode=none`: 无密码分享

3. **分享执行**:
   - `ShareWorker` 单线程处理，与转存线程独立
   - 每次操作前同样执行节流逻辑
   - 成功后保存分享链接和密码到队列

4. **结果导出**:
   - `get_share_results()` 返回已完成的任务
   - 自动组合链接和密码为 `url?pwd=xxxx` 格式
   - 支持按 `session_tag` 过滤（仅返回当前会话结果）

### 3.3 账号切换与并发场景

```mermaid
sequenceDiagram
    participant UI1 as WebUI (账号A)
    participant UI2 as WebUI (账号B)
    participant API as Flask API
    participant CSA as CoreService (A)
    participant CSB as CoreService (B)
    participant BAIDU as 百度网盘

    UI1->>API: POST /api/transfer/start<br/>{"account": "main"}
    API->>API: get_service("main")
    API->>CSA: 创建/获取 CoreService (A)
    CSA->>CSA: 启动 TransferWorker (A)
    API-->>UI1: 启动成功

    UI2->>API: POST /api/share/start<br/>{"account": "backup"}
    API->>API: get_service("backup")
    API->>CSB: 创建/获取 CoreService (B)
    CSB->>CSB: 启动 ShareWorker (B)
    API-->>UI2: 启动成功

    par 账号 A 转存
        CSA->>BAIDU: 转存操作 (Cookie A)
    and 账号 B 分享
        CSB->>BAIDU: 分享操作 (Cookie B)
    end

    Note over CSA,CSB: ⚠️ 风险：两个账号的<br/>Throttler 独立计数，<br/>可能绕过全局限流
```

**并发风险**:
- 多个账户的 `CoreService` 实例完全独立
- 每个账户的 `Throttler` 独立计数，无法防止多账户并发触发全局风控
- 建议改进：实现全局节流器或账户级别的操作协调机制

---

## 4. 持久化策略

### 4.1 当前持久化方案

| 数据类型 | 存储位置 | 格式 | 说明 |
|---------|---------|------|------|
| 配置文件 | `%APPDATA%/BaiduPanTool/settings.json` | JSON | 节流参数、性能设置 |
| Cookie | `%APPDATA%/BaiduPanTool/cookie.txt` | 纯文本 | 单账户 Cookie（兼容旧版本） |
| 环境变量 | `.env` 文件 | 键值对 | 多账户 Cookie、API Key |
| 队列数据 | **内存** | 无 | ⚠️ 服务重启后丢失 |

### 4.2 持久化缺失分析

**当前问题**:
1. **队列数据无持久化**: 
   - `transfer_queue` 和 `share_queue` 仅存在于内存
   - 服务重启或崩溃后，未完成的任务全部丢失
   - 无法恢复中断的批次

2. **无历史记录**:
   - 已完成的任务数据不保留
   - 无法查询历史转存/分享记录
   - 无法生成统计报表

3. **Session Tag 简单**:
   - 仅基于时间戳，无唯一性保证
   - 并发导入时可能冲突

**代码中的 sqlite3 导入**:
```python
import sqlite3  # 仅导入，未使用
```
- `core_service.py` 中导入了 `sqlite3`，但实际未使用
- 可能是预留的持久化方案（未实现）

### 4.3 持久化改进建议（Stage 1）

**方案 1：轻量级 JSON 文件持久化**
```python
# 保存队列
def save_queues():
    data = {
        'transfer_queue': self.transfer_queue,
        'share_queue': self.share_queue,
        'session_tag': self.session_tag
    }
    with open(queue_file, 'w') as f:
        json.dump(data, f)

# 加载队列
def load_queues():
    if os.path.exists(queue_file):
        with open(queue_file, 'r') as f:
            data = json.load(f)
            self.transfer_queue = data['transfer_queue']
            self.share_queue = data['share_queue']
            self.session_tag = data['session_tag']
```

**方案 2：SQLite 数据库**
```sql
-- 转存任务表
CREATE TABLE transfer_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_tag TEXT,
    title TEXT,
    share_link TEXT,
    share_password TEXT,
    target_path TEXT,
    status TEXT,
    created_at TEXT,
    completed_at TEXT,
    error_message TEXT,
    filename TEXT
);

-- 分享任务表
CREATE TABLE share_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_tag TEXT,
    title TEXT,
    fs_id INTEGER,
    file_name TEXT,
    file_path TEXT,
    status TEXT,
    share_link TEXT,
    share_password TEXT,
    expiry INTEGER,
    created_at TEXT,
    completed_at TEXT,
    error_message TEXT
);
```

**推荐**:
- Stage 1 先实现 JSON 文件持久化（简单、快速）
- Stage 2 再迁移到 SQLite（支持查询、统计、历史记录）

---

## 5. 关键技术点与约束

### 5.1 线程安全

**锁机制**:
```python
class TransferWorker:
    _state_lock = threading.Lock()    # 保护 is_running, is_paused
    _queue_lock = threading.Lock()    # 保护 transfer_queue
```

**线程边界**:
- `TransferWorker` 和 `ShareWorker` 独立线程，不共享队列
- 同一队列仅被一个工作线程访问，避免竞态条件
- `Throttler` 实例被多个工作线程共享（⚠️ 当前无锁保护）

**风险**:
- `Throttler.consec_fail` 等状态变量无锁保护
- 多账户并发时，不同 `CoreService` 的 `Throttler` 独立，可能绕过全局限流

### 5.2 节流策略权衡

**当前策略**:
- 随机延迟：0.5~1.5 秒
- 时间窗口：60 秒内最多 50 次操作
- 连续失败暂停：5 次失败后暂停 60 秒

**权衡分析**:
- **保守 vs 激进**: 当前策略偏保守，适合长期稳定运行
- **效率 vs 安全**: 可通过调整 `ops_per_window` 提高效率，但风险增加
- **账号价值**: 建议用户根据账号价值调整策略（贵重账号用更保守策略）

### 5.3 错误处理哲学

**分类策略**:
1. **可跳过错误**（`SKIP_ON_ERRORS`）: 明确无法恢复的错误
   - 链接失效（-1）
   - 访问频繁（-62）
   - 容量不足（-10）
   - 同名冲突（-8）

2. **可重试错误**: 临时性网络问题
   - 连接超时
   - HTTP 5xx 错误
   - 由适配器层的 `@simple_retry` 自动重试

3. **致命错误**: 需要人工介入
   - Cookie 失效（-4, -6）
   - 登录无效

**处理原则**:
- 自动化优先：能自动处理的不打扰用户
- 快速失败：无法恢复的错误立即跳过
- 保守暂停：连续失败时暂停保护账号

### 5.4 回调与扩展性

**当前回调机制**:
```python
transfer_worker = TransferWorker(
    transfer_queue,
    adapter,
    throttler,
    on_progress=lambda idx, status: self.log(f"进度: {idx} - {status}"),
    on_completed=lambda idx, path: self.log(f"成功: {idx} -> {path}"),
    on_failed=lambda idx, error: self.log(f"失败: {idx} - {error}"),
    log_callback=self.log
)
```

**扩展点**:
- `on_progress`: 可用于 WebSocket 实时推送
- `on_completed`: 可用于触发后续操作（如自动分享）
- `log_callback`: 可用于日志聚合、监控告警

---

## 6. 技术债务与 Stage 1 改进建议

### 6.1 高优先级

#### 6.1.1 队列持久化 ⭐⭐⭐

**问题**: 服务重启后任务丢失

**方案**:
```python
class CoreService:
    def __init__(self, cookie: str = None, config: Dict[str, Any] = None, 
                 persistence_file: str = None):
        self.persistence_file = persistence_file or \
            os.path.join(appdata_dir(), 'queues.json')
        self.load_queues()  # 启动时加载
    
    def load_queues(self):
        if os.path.exists(self.persistence_file):
            with open(self.persistence_file, 'r') as f:
                data = json.load(f)
                self.transfer_queue = data.get('transfer_queue', [])
                self.share_queue = data.get('share_queue', [])
                self.session_tag = data.get('session_tag', self._gen_session_tag())
    
    def save_queues(self):
        with open(self.persistence_file, 'w') as f:
            json.dump({
                'transfer_queue': self.transfer_queue,
                'share_queue': self.share_queue,
                'session_tag': self.session_tag
            }, f, indent=2, ensure_ascii=False)
    
    # 在任务状态变化时自动保存
    def _update_task_status(self, queue, index, status):
        queue[index]['status'] = status
        self.save_queues()  # 自动持久化
```

#### 6.1.2 API 响应格式标准化 ⭐⭐⭐

**问题**: 响应格式不一致，前端解析困难

**方案**:
```python
class APIResponse:
    """统一 API 响应格式"""
    @staticmethod
    def success(data=None, message="操作成功"):
        return jsonify({
            'success': True,
            'data': data,
            'message': message,
            'errno': 0
        })
    
    @staticmethod
    def error(error: str, errno: int = -1, http_status: int = 400):
        return jsonify({
            'success': False,
            'error': error,
            'errno': errno,
            'data': None
        }), http_status

# 使用示例
@app.route('/api/transfer/status')
@require_auth_and_account
def get_transfer_status(service):
    status = service.get_transfer_status()
    return APIResponse.success(data=status)
```

#### 6.1.3 全局节流协调器 ⭐⭐

**问题**: 多账户独立节流，可能触发全局风控

**方案**:
```python
class GlobalThrottler:
    """全局节流协调器 - 跨账户限流"""
    _instance = None
    _lock = threading.Lock()
    
    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        self.global_ops_count = 0
        self.global_window_start = time.time()
        self.global_lock = threading.Lock()
    
    def check_global_limit(self, max_global_ops: int = 100, window_sec: int = 60):
        """检查全局限流"""
        with self.global_lock:
            now = time.time()
            if now - self.global_window_start > window_sec:
                self.global_window_start = now
                self.global_ops_count = 0
            
            if self.global_ops_count >= max_global_ops:
                time.sleep(30)  # 全局休息
                self.global_window_start = time.time()
                self.global_ops_count = 0
            
            self.global_ops_count += 1

# 在 Throttler.tick() 中调用
def tick(self):
    GlobalThrottler().check_global_limit()
    # ... 原有逻辑
```

### 6.2 中优先级

#### 6.2.1 WebSocket 实时推送 ⭐⭐

**问题**: 前端需轮询获取状态，效率低

**方案**:
```python
from flask_socketio import SocketIO, emit

socketio = SocketIO(app, cors_allowed_origins="*")

# 在 TransferWorker 回调中推送
def on_progress(idx, status):
    socketio.emit('transfer_progress', {
        'index': idx,
        'status': status,
        'account': current_account
    }, namespace='/tasks')

# 前端订阅
socket.on('transfer_progress', (data) => {
    updateTaskUI(data.index, data.status);
});
```

#### 6.2.2 日志系统重构 ⭐⭐

**问题**: 日志分散在各 `CoreService` 实例，无法全局查询

**方案**:
```python
import logging
from logging.handlers import RotatingFileHandler

def setup_logging():
    """设置统一日志系统"""
    log_file = os.path.join(appdata_dir(), 'baidu_pan.log')
    
    handler = RotatingFileHandler(
        log_file, 
        maxBytes=10*1024*1024,  # 10MB
        backupCount=5
    )
    
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    handler.setFormatter(formatter)
    
    logger = logging.getLogger('baidu_pan')
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    
    return logger

# 使用示例
logger = setup_logging()
logger.info(f"[{current_account}] 转存成功: {share_link}")
```

#### 6.2.3 错误码国际化 ⭐

**问题**: 错误消息硬编码中文，难以国际化

**方案**:
```python
# error_codes.json
{
    "zh_CN": {
        "-1": "链接错误，链接失效或缺少提取码",
        "-4": "转存失败，无效登录"
    },
    "en_US": {
        "-1": "Link error, invalid or missing code",
        "-4": "Transfer failed, invalid login"
    }
}

class ErrorCodeTranslator:
    def __init__(self, lang='zh_CN'):
        with open('error_codes.json') as f:
            self.messages = json.load(f)[lang]
    
    def get_message(self, errno: int) -> str:
        return self.messages.get(str(errno), f"Unknown error: {errno}")
```

### 6.3 低优先级

#### 6.3.1 任务依赖链 ⭐

**场景**: 转存完成后自动触发分享

**方案**:
```python
class CoreService:
    def add_transfer_task_with_share(self, share_link, share_password, 
                                      target_path, share_config):
        """添加转存任务，成功后自动添加分享任务"""
        task = {
            # ... 转存任务字段
            'on_complete_action': 'share',
            'share_config': share_config  # 分享参数
        }
        self.transfer_queue.append(task)

# 在 TransferWorker.on_completed 中
def on_completed(self, index, target_path):
    task = self.transfer_queue[index]
    if task.get('on_complete_action') == 'share':
        # 自动添加分享任务
        files = self.adapter.list_dir(target_path)
        for file in files:
            self.service.add_share_task(file['fs_id'], **task['share_config'])
```

#### 6.3.2 任务优先级队列 ⭐

**场景**: 紧急任务优先处理

**方案**:
```python
import heapq

class PriorityQueue:
    def __init__(self):
        self._queue = []
        self._index = 0
    
    def push(self, item, priority=5):
        heapq.heappush(self._queue, (priority, self._index, item))
        self._index += 1
    
    def pop(self):
        return heapq.heappop(self._queue)[-1]

# 在 CoreService 中使用
self.transfer_queue = PriorityQueue()
```

---

## 7. 跨文档关联

### 7.1 与 3.md 的关系

[3.md](../../wp/3.md) 定义了功能需求和技术规范，本文档提供了架构实现细节：

| 3.md 需求 | whitebox.md 实现 |
|-----------|------------------|
| 三层架构设计 | 第 2 章详细分层说明 |
| 单线程队列约束 | 2.2.3 工作线程模型 |
| 节流策略 | 2.2.4 Throttler 类 |
| 错误跳过逻辑 | 2.2.5 SKIP_ON_ERRORS |
| 递归遍历功能 | 2.2.7 标题映射 + 3.2 分享流程 |
| 多账户支持 | 2.3.2 多账户管理 |

### 7.2 与 WEBUI_DEV_GUIDE.md 的关系

[WEBUI_DEV_GUIDE.md](../../wp/WEBUI_DEV_GUIDE.md) 提供开发指南，本文档提供架构基础：

| WEBUI_DEV_GUIDE.md 章节 | whitebox.md 对应 |
|------------------------|------------------|
| 2.1 分层概览 | 第 2 章三层架构 |
| 3.3 API 设计规范 | 2.3.3 API 认证 + 2.3.4 核心端点 |
| 4.4 前端行为与 API 对应 | 第 3 章数据流分析 |
| 5.1 分层规范 | 1.1 核心设计原则 |

**建议阅读顺序**:
1. **whitebox.md**（本文档）- 理解系统架构
2. **WEBUI_DEV_GUIDE.md** - 学习开发规范
3. **3.md** - 查阅功能需求细节

---

## 8. 总结与展望

### 8.1 当前架构优势

1. ✅ **清晰的三层分离**: 适配器/业务/接口职责明确
2. ✅ **单线程队列**: 避免并发冲突，简化状态管理
3. ✅ **节流策略完善**: 多层次保护账号安全
4. ✅ **错误分类精细**: 区分跳过/重试/致命错误
5. ✅ **多账户支持**: 环境变量配置，独立服务实例
6. ✅ **无 GUI 依赖**: 业务核心可用于命令行、WebUI、API

### 8.2 主要限制

1. ⚠️ **无持久化**: 队列数据存在于内存，重启丢失
2. ⚠️ **响应格式不统一**: API 接口缺乏标准化
3. ⚠️ **多账户节流不协调**: 独立 Throttler 可能绕过全局限流
4. ⚠️ **无实时推送**: 前端需轮询获取状态
5. ⚠️ **日志分散**: 缺乏全局日志查询能力
6. ⚠️ **依赖网页结构**: 百度接口变化需要修改适配器

### 8.3 Stage 1 路线图

**Phase 1: 稳定性增强**（优先级：高）
- [ ] 实现队列 JSON 文件持久化
- [ ] 统一 API 响应格式
- [ ] 实现全局节流协调器
- [ ] 添加 Throttler 线程安全锁

**Phase 2: 可观测性提升**（优先级：中）
- [ ] 集成 WebSocket 实时推送
- [ ] 重构日志系统（RotatingFileHandler）
- [ ] 添加任务执行统计（成功率、平均耗时）
- [ ] 实现健康检查接口增强版

**Phase 3: 功能扩展**（优先级：低）
- [ ] 任务依赖链（转存后自动分享）
- [ ] 优先级队列
- [ ] 错误码国际化
- [ ] SQLite 持久化（替代 JSON）

### 8.4 未来架构演进方向

**微服务化**（Stage 2+）:
- 拆分转存服务和分享服务为独立进程
- 使用消息队列（Redis/RabbitMQ）解耦
- 支持水平扩展（多进程/多机器）

**监控与告警**（Stage 2+）:
- 集成 Prometheus 指标采集
- Grafana 可视化监控面板
- 告警通知（邮件/钉钉/企业微信）

**高可用性**（Stage 3+）:
- 服务状态外部化（Redis/Etcd）
- 任务队列持久化到消息队列
- 故障自动恢复（Supervisor/K8s）

---

## 附录

### A. 关键文件清单

```text
wp/
├── baidu_pan_adapter.py       # 适配器层（1255 行）
├── core_service.py            # 业务核心层（984 行）
├── api_server.py              # API 层（760 行）
├── 3.md                       # 功能需求文档
└── WEBUI_DEV_GUIDE.md         # 开发指南

docs/
└── architecture/
    └── whitebox.md            # 本文档
```

### B. 环境变量配置模板

```bash
# .env 文件模板

# API 安全
API_SECRET_KEY=your_random_secret_key_here

# 默认账户
DEFAULT_ACCOUNT=main

# 账户配置（格式：ACCOUNT_{名称}_COOKIE）
ACCOUNT_MAIN_COOKIE=BAIDUID=xxx;BDUSS=yyy;STOKEN=zzz;...
ACCOUNT_BACKUP_COOKIE=BAIDUID=aaa;BDUSS=bbb;STOKEN=ccc;...

# 可选：数据库配置（Stage 1 使用）
# DB_PATH=/path/to/baidu_pan.db
```

### C. 配置文件示例

```json
{
    "throttle": {
        "jitter_ms_min": 500,
        "jitter_ms_max": 1500,
        "ops_per_window": 50,
        "window_sec": 60,
        "window_rest_sec": 20,
        "max_consecutive_failures": 5,
        "pause_sec_on_failure": 60,
        "backoff_factor": 1.5,
        "cooldown_on_errno_-62_sec": 120
    },
    "persistence": {
        "queue_file": "queues.json",
        "auto_save_interval": 10
    },
    "logging": {
        "level": "INFO",
        "file": "baidu_pan.log",
        "max_bytes": 10485760,
        "backup_count": 5
    }
}
```

### D. 术语表

| 术语 | 英文 | 说明 |
|------|------|------|
| 转存 | Transfer | 将分享链接的文件保存到自己网盘 |
| 分享 | Share | 生成文件/目录的分享链接 |
| 提取码 | Password/Code | 分享链接的访问密码（4 位） |
| fs_id | File System ID | 百度网盘文件/目录的唯一标识 |
| bdstoken | Baidu Token | 百度网盘 API 访问令牌 |
| Session Tag | 会话标识 | 任务批次的唯一标识（时间戳） |
| Throttler | 节流器 | 控制 API 调用频率的组件 |
| SKIP_ON_ERRORS | 跳过错误集合 | 不重试直接跳过的错误码列表 |

---

**文档版本**: 1.0  
**最后更新**: 2024  
**维护者**: 项目团队  
**反馈渠道**: [GitHub Issues]

---

**本文档结束**
