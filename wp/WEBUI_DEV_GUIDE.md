# 百度网盘批量工具

# 独立开发方案与技术规范（WebUI/GUI 版）

> 面向：正在从脚本开发走向工程化的新手开发者
>
> 目标：用尽量少的代码和尽量清晰的分层，完整实现当前 GUI 项目的功能需求，并形成可复用的编程思维范式。

核心原则只有一句话：

> **只保留一个业务核心，界面（GUI / WebUI）永远只是壳。**

你当前项目中，已经具备非常优秀的核心：

- `baidu_pan_adapter.py`：与百度网盘网页交互的适配器
- `wp/core_service.py`：转存、分享、节流、错误处理等核心业务服务
- `wp/api_server.py`：Flask API 服务（多账户、API Key 认证）

下面的设计全部围绕这三者展开。

---

## 1. 功能需求梳理（以当前 GUI 为标准）

本方案要覆盖的功能与当前 GUI 项目等价：

### 1.1 账号 / 登录

- 支持多账户配置（环境变量或配置文件中维护多个 Cookie）。
- 每个请求可指定账号（如 `account=main`、`account=backup`）。
- 服务启动时自动为默认账号创建并登录 `CoreService` 实例。

### 1.2 浏览网盘

- 查看指定路径（如 `/`、`/软件`）下的文件 / 文件夹列表。
- 列表字段：
  - 名称：`name`
  - 路径：`path`
  - 是否目录：`isdir`
  - 大小：`size`
  - 修改时间：`mtime`
  - `fs_id`（供后续分享使用）
- 支持通过点击目录树 / 双击文件夹进入子目录。

### 1.3 转存（批量）

- 从 CSV 导入批量转存任务：
  - 列：`标题`、`链接`、`提取码`、`保存位置`
  - 最低约束：`链接` 必填，其余可留空并有合理默认值。
- 可单个添加转存任务。
- 启动转存任务队列。
- 可暂停 / 继续 / 停止当前批次。
- 实时查看队列状态：
  - pending / running / completed / failed / skipped
  - 每个任务的错误信息、目标目录等。

### 1.4 分享（批量）

- 从指定目录批量生成分享链接：
  - 支持普通模式：仅当前目录内容。
  - 支持递归模式：遍历子目录，收集所有文件。
- 分享参数：
  - 有效期：0（永久）、1、7、30 天
  - 提取码策略：
    - 固定提取码（自定义 4 位）
    - 随机提取码
    - 无提取码
- 将转存结果中的“文件名”与分享队列的“标题”做映射（CoreService 中已实现）。
- 支持查看分享结果列表，包含：
  - 标题
  - 文件名 / 目录名
  - 分享链接
  - 提取码
- 支持清理旧 session 的已完成分享任务。

### 1.5 日志与状态

- 查看服务整体健康状态（`/api/health`）。
- 查看当前有哪些账户可用。
- 在转存 / 分享过程中实时查看关键日志：
  - 成功 / 失败 / 跳过的任务
  - 错误码及其含义

---

## 2. 总体架构设计（三层结构）

### 2.1 分层概览

整个系统拆分为三层：

1. **适配器层（Adapter Layer）**
   - 文件：`baidu_pan_adapter.py`
   - 职责：与百度网盘网站交互，封装所有 HTTP 请求、Cookie、HTML 解析、错误码等。
   - 对外暴露：
     - `init(cookie) -> bool`
     - `list_dir(path) -> list[dict] | errno`
     - `transfer(share_url, password, target_path) -> errno`
     - `create_share(fs_id, expiry, password) -> str | errno`
     - 以及内部使用的工具函数（解析分享页等）。

2. **业务层（Core Service Layer）**
   - 文件：`wp/core_service.py`
   - 职责：
     - 管理转存队列 / 分享队列（列表 + 状态字段）。
     - 管理线程（`TransferWorker`、`ShareWorker`）。
     - 节流、重试、错误分类（`Throttler` + `SKIP_ON_ERRORS`）。
     - 定义清晰的业务方法：
       - 登录：`login(cookie)`
       - 转存相关：`add_transfer_tasks_from_csv`, `add_transfer_task`, `start_transfer`, `pause_transfer`, ...
       - 分享相关：`add_share_tasks_from_path`, `start_share`, `pause_share`, `get_share_results`, ...
       - 状态查询：`get_transfer_status`, `get_share_status`
   - 重要约束：**不依赖任何 GUI / HTTP 框架**；仅依赖适配器和标准库。

3. **接口 / 展示层（API + WebUI / GUI）**
   - 文件：`wp/api_server.py` + 未来的 WebUI（或 PyQt GUI）。
   - 职责：
     - 负责请求输入与输出（HTTP 请求、GUI 按钮点击、表单等）。
     - 调用 `CoreService` 方法完成业务。
     - 将结果序列化为 JSON / 渲染到界面。
   - **不得在此层编写转存 / 分享的业务算法**（例如错误码跳过逻辑、节流逻辑等）。

### 2.2 为什么要坚持这三层

- 避免在多个地方重复写业务逻辑（现在 GUI 工程的问题）。
- API 和 WebUI 可以独立演化：
  - 可以先只有 API，再逐步开发 WebUI / GUI；
  - 未来可以接入 n8n、Node-RED、命令行等。
- 任何有关百度网页结构变化的修复，都只动 `baidu_pan_adapter.py` 或 `CoreService`，不会波及 WebUI 代码。

---

## 3. 后端 API 设计规范

本节给出一套覆盖当前 GUI 需求的 HTTP API 设计，基于 `wp/api_server.py` 进行实现或补充。

通用约定：

- 所有接口路径前缀：`/api`。
- 所有接口都使用 JSON 返回：

```json
{
  "success": true,
  "data": {},
  "error": "",
  "errno": 0
}
```

- 认证：
  - 所有需要敏感操作的接口（除 `/api/health` 外）必须在 Header 中携带：
    - `X-API-Key: <你的密钥>`
  - 由 `api_server.py` 中的 `verify_api_key()` 校验。
- 多账户：
  - 账号名通过 `account` 参数传递，可来自：
    - JSON Body
    - Form Data
    - Query 参数
  - 若未指定，则使用环境变量 `DEFAULT_ACCOUNT` 或 `'main'`。

### 3.1 健康检查

- `GET /api/health`
  - 描述：检查服务是否运行正常，并返回可用账户列表。
  - 响应示例：

    ```json
    {
      "status": "ok",
      "message": "BaiduPan API服务运行正常",
      "accounts": ["main", "backup"]
    }
    ```

### 3.2 登录（兼容接口）

> 注意：在多账户模式下，更推荐在环境变量中配置 Cookie，并通过 `get_service()` 自动登录。

- `POST /api/login`
  - Body(JSON)：
    - `cookie`: 可选；若不提供则尝试自动登录。
  - 用途：兼容旧逻辑或手动更新 Cookie。

### 3.3 文件系统浏览

（需要在 `api_server.py` 中新增）

- `GET /api/fs/list`
  - Header：`X-API-Key`
  - Query 参数：
    - `path`: 必填，如 `/`、`/软件`。
    - `account`: 可选。
  - 内部逻辑：
    - 通过 `get_service(account)` 获取 `CoreService`。
    - 调用 `service.adapter.list_dir(path)`。
    - 将返回的列表标准化为：

      ```json
      {
        "success": true,
        "data": [
          {
            "fs_id": 123,
            "name": "文件名",
            "path": "/xxx",
            "isdir": 0,
            "size": 1024,
            "mtime": "2024-01-01 12:00:00"
          }
        ]
      }
      ```

- （可选）`GET /api/fs/tree`
  - 根据需要实现：
    - 仅返回目录树结构，用于左侧目录树；
    - 也可以在前端通过多次调用 `/api/fs/list` 自己构建树。

### 3.4 转存任务接口

你在 `api_server.py` 中已实现以下接口：

- `POST /api/transfer/import`
  - 支持 JSON 和 CSV 文件上传两种方式。
  - 调用：`service.add_transfer_tasks_from_csv()`。

- `POST /api/transfer/add`
  - 添加单个转存任务（当前版本未加认证，可按需要加上 `@require_auth_and_account`）。

- `POST /api/transfer/start`
  - 调用：`service.start_transfer()`。

- `POST /api/transfer/pause`
  - 调用：`service.pause_transfer()`。

- `POST /api/transfer/resume`
  - 调用：`service.resume_transfer()`。

- `POST /api/transfer/stop`
  - 调用：`service.stop_transfer()`。

- `GET /api/transfer/status`
  - 调用：`service.get_transfer_status()`，返回包括队列明细在内的整体状态。

### 3.5 分享任务接口

你在 `api_server.py` 中已实现以下接口：

- `POST /api/share/add_from_path`
  - 从指定路径添加分享任务，可选递归。
  - 调用：`service.add_share_tasks_from_path(path, expiry, password, recursive)`。

- `POST /api/share/start`
  - 调用：`service.start_share()`。

- `GET /api/share/status`
  - 调用：`service.get_share_status()`。

- `GET /api/share/results`
  - 调用：`service.get_share_results()`。

- `POST /api/share/pause`
  - 调用：`service.pause_share()`。

- `POST /api/share/resume`
  - 调用：`service.resume_share()`。

- `POST /api/share/stop`
  - 调用：`service.stop_share()`。

- `POST /api/share/clear_old`
  - 调用：`service.clear_old_share_tasks()`。

### 3.6 单条处理（转存 + 分享一条）

- `POST /api/process_single`
  - 适用于 n8n 等工作流系统一条条处理：
    - 先转存，再获取列表找到最新文件，再分享，返回完整分享链接。
  - 已在 `api_server.py` 中实现，内部完全基于 `CoreService` 与 `BaiduPanAdapter`。

---

## 4. WebUI 开发方案

> 如果你选择继续用 PyQt，也可以直接用 PyQt 作为“API 客户端”，整体思想不变：PyQt 只发 HTTP 请求，不直接调用适配器。

### 4.1 技术栈建议

以 WebUI 为例，推荐栈：

- 构建工具：Vite
- 前端框架：Vue 3（Composition API）
- UI 组件库：Element Plus 或 Ant Design Vue
- HTTP 客户端：axios

当然，你可以用 React / Svelte 等，只要遵守“前端不写业务逻辑”的原则即可。

### 4.2 前端目录结构示例

```text
webui/
  src/
    api/          # 所有 HTTP 调用封装
      index.ts
    views/        # 页面
      HealthView.vue
      BrowseView.vue
      TransferView.vue
      ShareView.vue
    components/   # 可复用组件
      FileTable.vue
      TaskTable.vue
      AccountSelector.vue
    store/        # 简单状态管理（可选）
    main.ts
  index.html
  vite.config.ts
```

### 4.3 API 封装（前端）

在 `src/api/index.ts` 中集中封装所有接口：

- `getHealth()`
- `listFs(path, account)`
- `importTransferTasks(data)`
- `startTransfer(account)`
- `getTransferStatus(account)`
- `addShareTasksFromPath(...)`
- `startShare(account)`
- `getShareStatus(account)`
- `getShareResults(account)`

所有函数都遵守：

- 只关心：URL、method、参数、返回值类型。
- 不在这里写任何队列或重试逻辑。

### 4.4 页面行为与后端 API 对应关系

1. **设置 / 账号页面**
   - 初始加载：调用 `getHealth()`，显示可用账户列表。
   - 用户从下拉框选择当前账户，将其保存在前端状态（store / ref）。

2. **文件浏览页面**
   - 当前路径保存在前端状态：`currentPath`。
   - 当用户：
     - 点击目录树节点 → `listFs(path, account)`，更新文件列表。
     - 双击文件夹行 → 设置 `currentPath = row.path`，再次调用 `listFs`。
     - 点击“刷新”按钮 → 使用当前 `currentPath` 调用 `listFs`。

3. **转存队列页面**
   - 上传 CSV：
     - 前端将文件直接 POST 到 `/api/transfer/import`（multipart/form-data）。
   - 手动添加：
     - 前端构造 JSON 调用 `/api/transfer/add`。
   - 开始转存 / 暂停 / 继续 / 停止：
     - 直接调用对应 API。
   - 定时轮询 `/api/transfer/status`（例如每 3~5 秒）更新表格。

4. **分享管理页面**
   - 用户输入路径 / 选择有效期 / 提取码策略 → 调用 `/api/share/add_from_path`。
   - 点击“开始分享”：调用 `/api/share/start`。
   - 定时轮询 `/api/share/status`，查看进度。
   - 查看结果：调用 `/api/share/results`。
   - 清理旧任务：`/api/share/clear_old`。

### 4.5 前端编码规范

- 所有与网盘相关的逻辑 **不得写在前端**：
  - 不解析百度链接；
  - 不处理错误码；
  - 不进行节流或重试。
- 前端只做：
  - 输入校验（如必填字段提示）；
  - 结果展示（表格 / 提示信息）；
  - 与用户交互（按钮、弹窗）。

---

## 5. 编码与设计技术规范

### 5.1 分层规范（再次强调）

- **适配器层（`baidu_pan_adapter.py`）**
  - 只处理 HTTP / HTML / Cookie / 百度接口。
  - 不直接暴露给前端。

- **业务层（`core_service.py`）**
  - 所有转存 / 分享的业务流程、队列结构、节流策略都在这里。
  - GUI、WebUI、API 不重复实现这些逻辑。

- **接口层（`api_server.py` / GUI）**
  - 不做业务，只调用 `CoreService`，并进行输入输出转换。

### 5.2 API 设计规范

- 所有 API 使用统一 JSON 格式：

  ```json
  {
    "success": true,
    "data": {},
    "error": "",
    "errno": 0
  }
  ```

- 失败时：
  - `success = false`
  - `error` 写明原因
  - `errno` 填写适配器错误码（如有），方便前端显示。

- 安全性：
  - 所有敏感接口必须验证 `X-API-Key`。
  - API Key 放在 `.env` 文件中，通过 `dotenv` 加载。

### 5.3 命名与结构规范

- 类、函数命名清晰表达职责：
  - `add_transfer_tasks_from_csv`
  - `get_transfer_status`
  - `add_share_tasks_from_path`
- 不用缩写不明的变量名（如 `x`, `y` 等），队列元素统一使用字典结构，并在注释中说明字段。

### 5.4 学习与迭代规范

- 每次只改动一个“小闭环”：
  - 例如：先给 `api_server.py` 添加 `GET /api/fs/list`；
  - 用 curl 或 Postman 测试通过；
  - 再去 WebUI 接这个接口；
  - 整条链路稳定后，再进行下一步。

- 新需求出现时，先判断属于哪一层：
  - 如果是“业务规则改变”：改 `core_service.py`；
  - 如果是“百度网页变化”：改 `baidu_pan_adapter.py`；
  - 如果是“界面展示方式变化”：改 WebUI；
  - 避免在错误的层上动手。

---

## 6. 实施路线图（建议步骤）

1. **保留并确认核心**
   - 确认 `baidu_pan_adapter.py + wp/core_service.py + wp/api_server.py` 为唯一业务核心。
   - 删除或冻结 GUI 中重复实现业务逻辑的线程 / 队列代码（可以放到备份目录）。

2. **补全 API**
   - 在 `wp/api_server.py` 中新增：`GET /api/fs/list`（及可选的 `/api/fs/tree`）。
   - 用 curl / Postman 测试所有主要接口：
     - `/api/health`
     - `/api/fs/list?path=/`
     - `/api/transfer/import`
     - `/api/transfer/start`
     - `/api/transfer/status`
     - `/api/share/add_from_path`
     - `/api/share/start`
     - `/api/share/status`
     - `/api/share/results`

3. **搭建最小 WebUI 原型**
   - 用 Vite + Vue 3 创建项目。
   - 只做一个页面：
     - 输入 API Key、选择账号；
     - 调 `/api/health` 和 `/api/fs/list("/")`，渲染根目录列表。

4. **扩展到完整 WebUI**
   - 按本规范第 4 节添加：
     - 转存队列页面
     - 分享管理页面
     - 日志 / 状态展示

5. **逐步替换旧 GUI 使用场景**
   - 对于你日常使用的操作场景（例如批量转存某个 CSV + 批量分享转存后文件），优先在 WebUI 中完成；
   - 若某些 PyQt 界面仍有价值，可以保留，但其内部也应仅通过 HTTP API 调用业务。

6. **长期维护**
   - 若百度网页接口变动：优先修复 `baidu_pan_adapter.py`；
   - 若业务规则变动（如错误码处理规则）：修改 `CoreService`；
   - 若仅是界面体验调整：只改 WebUI。

---

通过这套方案，你可以：

- 利用已有的成熟核心（适配器 + CoreService + API 服务）；
- 用更简单、更统一的方式实现现在 GUI 的全部功能；
- 在这个过程中真正掌握一套可复用的工程化思维，而不是只记一堆零散的“高大上”概念。
