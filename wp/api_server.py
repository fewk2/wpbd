"""
Flask API 服务器
提供HTTP API接口，可在Linux服务器上无头运行
"""
import os
import sys
import csv
import json
from dataclasses import dataclass
from functools import wraps
from typing import Dict, Any, Mapping, Optional

from flask import Flask, request, jsonify, g
from flask_cors import CORS
import io
from dotenv import load_dotenv

from core_service import CoreService, appdata_dir

app = Flask(__name__)
CORS(app)  # 允许跨域请求

# 全局服务实例（多账户）
services: Dict[str, CoreService] = {}


@dataclass
class AccountCredentials:
    name: str
    cookie: str
    source: str
    persisted_path: str


@dataclass
class AccountsConfig:
    api_secret_key: str
    default_account: Optional[str]
    accounts: Dict[str, AccountCredentials]


class AccountConfigError(Exception):
    """账户配置异常"""


accounts_config = AccountsConfig(
    api_secret_key="default_insecure_key",
    default_account=None,
    accounts={}
)


def cookie_storage_dir() -> str:
    """返回用于存储持久化 Cookie 的目录"""
    base_dir = os.path.join(appdata_dir(), 'cookies')
    os.makedirs(base_dir, exist_ok=True)
    return base_dir


def cookie_storage_path(account: str) -> str:
    """返回指定账户的持久化 Cookie 路径"""
    safe_name = account.replace('/', '_')
    return os.path.join(cookie_storage_dir(), f'{safe_name}.txt')


def save_cookie(account: str, cookie: str) -> str:
    """将Cookie保存到持久化文件，返回保存路径"""
    path = cookie_storage_path(account)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(cookie.strip())
    return path


def load_persisted_cookie(account: str) -> Optional[str]:
    """读取持久化的 Cookie"""
    path = cookie_storage_path(account)
    if os.path.exists(path):
        with open(path, 'r', encoding='utf-8') as f:
            value = f.read().strip()
            return value or None
    return None


def load_config() -> Dict[str, Any]:
    """加载Throttle等配置"""
    config_path = os.path.join(appdata_dir(), 'settings.json')
    if os.path.exists(config_path):
        with open(config_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {
        'throttle': {
            'jitter_ms_min': 500,
            'jitter_ms_max': 1500,
            'ops_per_window': 50,
            'window_sec': 60,
            'window_rest_sec': 20,
            'max_consecutive_failures': 5,
            'pause_sec_on_failure': 60,
            'backoff_factor': 1.5,
            'cooldown_on_errno_-62_sec': 120,
        }
    }


config: Dict[str, Any] = load_config()


def load_accounts_config(env: Optional[Mapping[str, str]] = None) -> AccountsConfig:
    """
    加载并验证账户配置
    :param env: 可选的环境变量映射，便于测试
    :return: AccountsConfig
    :raises AccountConfigError: 配置不合法时抛出
    """
    if env is None:
        load_dotenv()
        env_map = dict(os.environ)
    else:
        env_map = dict(env)

    accounts: Dict[str, AccountCredentials] = {}
    inline_accounts = set()

    file_keys = sorted(
        key for key in env_map.keys()
        if key.startswith('ACCOUNT_') and key.endswith('_COOKIE_FILE')
    )
    for key in file_keys:
        raw_name = key[len('ACCOUNT_'):-len('_COOKIE_FILE')].strip()
        if not raw_name:
            continue
        account_name = raw_name.lower()
        file_path = os.path.expanduser((env_map[key] or '').strip())
        if not file_path:
            raise AccountConfigError(f"{key} 为空，无法加载账户 {account_name} 的 Cookie 文件。")
        if not os.path.exists(file_path):
            raise AccountConfigError(f"找不到账户 {account_name} 的 Cookie 文件: {file_path}")
        with open(file_path, 'r', encoding='utf-8') as f:
            cookie = f.read().strip()
        if not cookie:
            raise AccountConfigError(f"账户 {account_name} 的 Cookie 文件 {file_path} 为空。")
        accounts[account_name] = AccountCredentials(
            name=account_name,
            cookie=cookie,
            source=f'file:{file_path}',
            persisted_path=cookie_storage_path(account_name),
        )

    cookie_keys = sorted(
        key for key in env_map.keys()
        if key.startswith('ACCOUNT_') and key.endswith('_COOKIE')
    )
    for key in cookie_keys:
        raw_name = key[len('ACCOUNT_'):-len('_COOKIE')].strip()
        if not raw_name:
            continue
        account_name = raw_name.lower()
        cookie_value = (env_map[key] or '').strip()
        if not cookie_value:
            raise AccountConfigError(f"账户 {account_name} 的环境变量 {key} 为空。")
        accounts[account_name] = AccountCredentials(
            name=account_name,
            cookie=cookie_value,
            source=f'env:{key}',
            persisted_path=cookie_storage_path(account_name),
        )
        inline_accounts.add(account_name)

    if not accounts:
        raise AccountConfigError("未找到任何账户配置。请设置 ACCOUNT_<NAME>_COOKIE 或 ACCOUNT_<NAME>_COOKIE_FILE 环境变量。")

    for name, entry in accounts.items():
        if name in inline_accounts:
            continue
        persisted_cookie = load_persisted_cookie(name)
        if persisted_cookie:
            entry.cookie = persisted_cookie
            entry.source = f'persisted:{entry.persisted_path}'

    default_account = env_map.get('DEFAULT_ACCOUNT')
    if default_account:
        default_account = default_account.strip().lower()
    elif 'main' in accounts:
        default_account = 'main'
    else:
        default_account = sorted(accounts.keys())[0]

    if default_account not in accounts:
        raise AccountConfigError(
            f"DEFAULT_ACCOUNT={default_account} 不在已配置的账户列表中: {', '.join(sorted(accounts.keys()))}"
        )

    api_key = env_map.get('API_SECRET_KEY')
    if not api_key:
        print("⚠️ 警告：未设置API_SECRET_KEY，建议设置以增强安全性")
        api_key = "default_insecure_key"

    return AccountsConfig(
        api_secret_key=api_key,
        default_account=default_account,
        accounts=accounts,
    )


def configure_accounts(settings: AccountsConfig) -> None:
    """应用账户配置到全局状态"""
    global accounts_config, services
    accounts_config = settings
    services = {}
    for entry in settings.accounts.values():
        print(f"✅ 加载账户: {entry.name} ({entry.source})")
    if settings.default_account:
        print(f"🎯 默认账户: {settings.default_account}")


def update_account_cookie(account: str, cookie: str, source: str = 'runtime:login') -> None:
    """更新账户cookie并刷新持久化文件"""
    global services
    cleaned = (cookie or '').strip()
    if not cleaned:
        raise AccountConfigError('Cookie 不能为空')

    if account not in accounts_config.accounts:
        raise AccountConfigError(f"Account '{account}' 未在配置中定义")

    entry = accounts_config.accounts[account]
    entry.cookie = cleaned
    entry.source = source
    entry.persisted_path = save_cookie(account, cleaned)
    # 清理旧的服务实例，触发重新登录
    services.pop(account, None)


def verify_api_key(request_key: str) -> bool:
    """验证API密钥"""
    return request_key == accounts_config.api_secret_key


def get_service(account: Optional[str] = None) -> Optional[CoreService]:
    """
    获取或创建指定账户的服务实例
    :param account: 账户名，若为 None 则使用默认账户
    :return: CoreService 实例，若失败返回 None
    """
    global services

    if not account:
        account = accounts_config.default_account or 'main'

    account = account.lower()

    if account in services and services[account].adapter:
        return services[account]

    if account not in accounts_config.accounts:
        print(f"❌ 账户 '{account}' 不在配置中")
        return None

    credentials = accounts_config.accounts[account]
    service = CoreService(credentials.cookie, config)
    success, error_msg = service.login(credentials.cookie)

    if success:
        services[account] = service
        print(f"✅ 账户 '{account}' 登录成功")
        return service
    else:
        print(f"❌ 账户 '{account}' 登录失败: {error_msg}")
        return None


def _resolve_account_from_request() -> Optional[str]:
    """从请求中解析 account 参数"""
    account = None
    if request.method in {'POST', 'PUT', 'PATCH'}:
        if request.is_json:
            payload = request.get_json(silent=True) or {}
            account = payload.get('account')
        if account is None and request.form:
            account = request.form.get('account')
    if account is None:
        account = request.args.get('account')
    return account.lower() if account else None


def require_auth_and_account(func=None, *, require_service: bool = True):
    """
    装饰器：验证API密钥并解析账户

    - 默认会注入 service 参数
    - 当 require_service=False 时，仅校验账户合法性，调用者需要使用 flask.g 获取账户
    """
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            api_key = request.headers.get('X-API-Key')
            if not api_key or not verify_api_key(api_key):
                return jsonify({
                    'success': False,
                    'error': 'Invalid or missing API key'
                }), 401

            account = _resolve_account_from_request()
            if not account:
                account = accounts_config.default_account

            if not account:
                return jsonify({
                    'success': False,
                    'error': 'Account must be specified'
                }), 401

            if account not in accounts_config.accounts:
                return jsonify({
                    'success': False,
                    'error': f'Unknown account: {account}'
                }), 401

            service = None
            if require_service:
                service = get_service(account)
                if not service:
                    return jsonify({
                        'success': False,
                        'error': f'Account not found or login failed: {account}'
                    }), 401

            g.account = account
            g.service = service

            if require_service:
                return f(service, *args, **kwargs)
            return f(*args, **kwargs)

        return wrapped

    if callable(func):
        return decorator(func)
    return decorator


@app.route('/api/health', methods=['GET'])
def health_check():
    """健康检查"""
    return jsonify({
        'status': 'ok',
        'message': 'BaiduPan API服务运行正常',
        'accounts': list(accounts_config.accounts.keys()),
        'default_account': accounts_config.default_account
    })


@app.route('/api/login', methods=['POST'])
@require_auth_and_account(require_service=False)
def login():
    """
    登录接口（已弃用，保留用于向后兼容）
    请求体: {"cookie": "BDUSS=..."} 可选

    推荐使用：在环境变量中配置 ACCOUNT_xxx_COOKIE，然后直接调用其他API
    """
    data = request.get_json() or {}
    account = g.account
    cookie = (data.get('cookie') or '').strip()

    if cookie:
        try:
            update_account_cookie(account, cookie, 'runtime:login')
        except AccountConfigError as exc:
            return jsonify({
                'success': False,
                'error': str(exc)
            }), 400

        service = get_service(account)
        if service:
            return jsonify({
                'success': True,
                'message': f'账户 {account} 登录成功',
                'account': account
            })
        return jsonify({
            'success': False,
            'error': f'账户 {account} 登录失败'
        }), 401

    existing_service = services.get(account)
    if existing_service and existing_service.adapter:
        return jsonify({
            'success': True,
            'message': f'账户 {account} 已登录',
            'account': account
        })

    service = get_service(account)
    if service:
        return jsonify({
            'success': True,
            'message': f'账户 {account} 已尝试登录',
            'account': account
        })

    return jsonify({
        'success': False,
        'error': f'账户 {account} 登录失败，请提供新的 cookie'
    }), 401


@app.route('/api/transfer/import', methods=['POST'])
@require_auth_and_account
def import_transfer_tasks(service):
    """
    导入转存任务（CSV格式）
    Headers: X-API-Key: your_secret_key
    请求体:
    {
        "account": "main",  # 可选，不填则使用默认账户
        "csv_data": [
            {"链接": "xxx", "提取码": "abc", "保存位置": "/path"},
            ...
        ],
        "default_target_path": "/批量转存"  # 可选
    }
    或者直接上传CSV文件（multipart/form-data）
    """

    # 支持两种方式：JSON和文件上传
    if request.content_type and 'multipart/form-data' in request.content_type:
        # 文件上传方式
        if 'file' not in request.files:
            return jsonify({
                'success': False,
                'error': '没有上传文件'
            }), 400

        file = request.files['file']
        default_target_path = request.form.get('default_target_path', '/批量转存')

        # 读取CSV
        try:
            content = file.read().decode('utf-8-sig')
            reader = csv.DictReader(io.StringIO(content))
            csv_data = list(reader)
        except Exception as e:
            return jsonify({
                'success': False,
                'error': f'CSV解析失败: {str(e)}'
            }), 400

    else:
        # JSON方式
        data = request.get_json()
        if not data or 'csv_data' not in data:
            return jsonify({
                'success': False,
                'error': '缺少csv_data参数'
            }), 400

        csv_data = data['csv_data']
        default_target_path = data.get('default_target_path', '/批量转存')

    # 添加任务
    count = service.add_transfer_tasks_from_csv(csv_data, default_target_path)

    if count > 0:
        return jsonify({
            'success': True,
            'message': f'已导入 {count} 个转存任务',
            'count': count
        })
    else:
        return jsonify({
            'success': False,
            'error': '没有有效的转存任务'
        }), 400


@app.route('/api/transfer/add', methods=['POST'])
@require_auth_and_account
def add_transfer_task(service):
    """
    添加单个转存任务
    Headers: X-API-Key: your_secret_key
    请求体:
    {
        "account": "main",        # 可选，不填则使用默认账户
        "share_link": "https://pan.baidu.com/s/xxx",
        "share_password": "abc",  # 可选
        "target_path": "/path"    # 可选
    }
    """
    data = request.get_json()
    if not data or 'share_link' not in data:
        return jsonify({
            'success': False,
            'error': '缺少share_link参数'
        }), 400

    share_link = data['share_link']
    share_password = data.get('share_password', '')
    target_path = data.get('target_path', '/批量转存')

    success = service.add_transfer_task(share_link, share_password, target_path)

    if success:
        return jsonify({
            'success': True,
            'message': '已添加转存任务'
        })
    else:
        return jsonify({
            'success': False,
            'error': '添加任务失败'
        }), 400


@app.route('/api/transfer/start', methods=['POST'])
@require_auth_and_account
def start_transfer(service):
    """
    开始转存任务
    Headers: X-API-Key: your_secret_key
    Body: {"account": "main"}  # 可选
    """
    success, error_msg = service.start_transfer()

    if success:
        return jsonify({
            'success': True,
            'message': '转存任务已启动'
        })
    else:
        return jsonify({
            'success': False,
            'error': error_msg
        }), 400


@app.route('/api/transfer/pause', methods=['POST'])
@require_auth_and_account
def pause_transfer(service):
    """暂停转存任务"""
    service.pause_transfer()
    return jsonify({
        'success': True,
        'message': '转存已暂停'
    })


@app.route('/api/transfer/resume', methods=['POST'])
@require_auth_and_account
def resume_transfer(service):
    """继续转存任务"""
    service.resume_transfer()
    return jsonify({
        'success': True,
        'message': '转存已继续'
    })


@app.route('/api/transfer/stop', methods=['POST'])
@require_auth_and_account
def stop_transfer(service):
    """停止转存任务"""
    service.stop_transfer()
    return jsonify({
        'success': True,
        'message': '转存已停止'
    })


@app.route('/api/transfer/status', methods=['GET'])
@require_auth_and_account
def get_transfer_status(service):
    """获取转存状态"""
    status = service.get_transfer_status()
    return jsonify({
        'success': True,
        'data': status
    })


@app.route('/api/share/add_from_path', methods=['POST'])
@require_auth_and_account
def add_share_from_path(service):
    """
    从指定路径添加分享任务
    Headers: X-API-Key: your_secret_key
    请求体: {
        "account": "main",
        "path": "/批量转存",
        "expiry": 0,           # 可选，有效期：0=永久, 1=1天, 7=7天, 30=30天
        "password": "1234",    # 可选，固定提取码，不填则随机生成
        "recursive": true      # 可选，是否递归遍历子目录，默认false
    }
    """
    data = request.get_json()
    if not data or 'path' not in data:
        return jsonify({
            'success': False,
            'error': '缺少path参数'
        }), 400

    path = data['path']
    expiry = data.get('expiry', 7)  # 默认7天
    password = data.get('password', None)  # 默认随机
    recursive = data.get('recursive', False)  # 默认不递归

    count = service.add_share_tasks_from_path(path, expiry=expiry, password=password, recursive=recursive)

    if count > 0:
        return jsonify({
            'success': True,
            'message': f'已添加 {count} 个分享任务',
            'count': count
        })
    else:
        return jsonify({
            'success': False,
            'error': '没有找到文件或添加失败'
        }), 400


@app.route('/api/share/start', methods=['POST'])
@require_auth_and_account
def start_share(service):
    """
    开始分享任务
    Headers: X-API-Key: your_secret_key
    Body: {"account": "main"}  # 可选
    """
    success, error_msg = service.start_share()

    if success:
        return jsonify({
            'success': True,
            'message': '分享任务已启动'
        })
    else:
        return jsonify({
            'success': False,
            'error': error_msg
        }), 400


@app.route('/api/share/status', methods=['GET'])
@require_auth_and_account
def get_share_status(service):
    """
    获取分享状态
    Headers: X-API-Key: your_secret_key
    Query: ?account=main  # 可选
    """
    status = service.get_share_status()
    return jsonify({
        'success': True,
        'data': status
    })


@app.route('/api/share/results', methods=['GET'])
@require_auth_and_account
def get_share_results(service):
    """
    获取分享结果
    Headers: X-API-Key: your_secret_key
    Query: ?account=main  # 可选
    """
    results = service.get_share_results()
    return jsonify({
        'success': True,
        'data': results,
        'count': len(results)
    })


@app.route('/api/share/pause', methods=['POST'])
@require_auth_and_account
def pause_share(service):
    """暂停分享任务"""
    service.pause_share()
    return jsonify({
        'success': True,
        'message': '分享已暂停'
    })


@app.route('/api/share/resume', methods=['POST'])
@require_auth_and_account
def resume_share(service):
    """继续分享任务"""
    service.resume_share()
    return jsonify({
        'success': True,
        'message': '分享已继续'
    })


@app.route('/api/share/stop', methods=['POST'])
@require_auth_and_account
def stop_share(service):
    """停止分享任务"""
    service.stop_share()
    return jsonify({
        'success': True,
        'message': '分享已停止'
    })


@app.route('/api/share/clear_old', methods=['POST'])
@require_auth_and_account
def clear_old_share_tasks(service):
    """
    清除旧session的已完成分享任务
    Headers: X-API-Key: your_secret_key
    Body: {"account": "main"}  # 可选
    """
    removed = service.clear_old_share_tasks()
    return jsonify({
        'success': True,
        'message': f'清除了 {removed} 个旧任务',
        'removed_count': removed
    })


@app.route('/api/process_single', methods=['POST'])
@require_auth_and_account
def process_single(service):
    """
    一次性处理单条记录：转存 + 分享
    用于n8n逐条循环处理

    请求体:
    {
        "account": "main",       # 可选
        "title": "文件标题",
        "link": "https://pan.baidu.com/s/xxx",
        "password": "1234",      # 提取码，可选
        "target_path": "/软件",  # 转存目录，可选，默认 /批量转存
        "share_expiry": 0,       # 分享有效期，可选，默认 7
        "share_password": "abcd" # 分享提取码（4位），可选，默认随机
    }

    返回:
    {
        "success": true,
        "data": {
            "title": "文件标题",
            "share_link": "https://pan.baidu.com/s/xxx?pwd=abcd"
        }
    }
    """
    from baidu_pan_adapter import generate_random_password
    from core_service import parse_pwd_from_link, build_link_with_pwd, remove_file_extension

    data = request.get_json()
    if not data:
        return jsonify({
            'success': False,
            'error': '缺少请求数据'
        }), 400

    # 获取参数
    title = data.get('title', '').strip()
    link = data.get('link', '').strip()
    password = data.get('password', '').strip()
    target_path = data.get('target_path', '/批量转存').strip()
    share_expiry = data.get('share_expiry', 7)
    share_password = data.get('share_password', '').strip()

    # 验证必填参数
    if not link:
        return jsonify({
            'success': False,
            'error': '缺少必填参数: link'
        }), 200  # 返回200，让n8n可以用IF判断

    # 如果链接中有密码，提取出来
    if not password:
        base_link, pwd = parse_pwd_from_link(link)
        if pwd:
            password = pwd
            link = base_link

    # 验证分享密码长度
    if share_password and len(share_password) != 4:
        return jsonify({
            'success': False,
            'error': '分享密码必须是4个字符'
        }), 200  # 返回200，让n8n可以用IF判断

    try:
        # 步骤1: 转存
        service.log(f"🔄 开始处理: {title or link[:30]}")
        service.throttler.tick()
        errno = service.adapter.transfer(link, password, target_path)

        if errno != 0:
            from baidu_pan_adapter import ERROR_CODES
            error_msg = f"转存失败 (错误码: {errno})"
            error_detail = ERROR_CODES.get(errno, '未知错误')
            service.log(f"❌ {error_msg} - {error_detail}")
            return jsonify({
                'success': False,
                'error': error_msg,
                'error_detail': error_detail,
                'errno': errno
            }), 200  # 返回200，让n8n可以用IF判断

        service.throttler.on_success()
        service.log(f"✅ 转存成功: {target_path}")

        # 步骤2: 获取转存后的文件信息
        items = service.adapter.list_dir(target_path)
        if isinstance(items, int) or not items:
            return jsonify({
                'success': False,
                'error': f'无法列出目录: {target_path}'
            }), 200  # 返回200，让n8n可以用IF判断

        # 找到最新的文件（刚转存的）
        # list_dir 返回的列表已按时间降序排序，items[0] 是最新的
        target_item = items[0]  # 最新转存的文件

        fs_id = target_item['fs_id']
        filename = target_item['server_filename']
        service.log(f"📄 找到文件: {filename} (fs_id={fs_id})")

        # 步骤3: 分享
        if not share_password:
            share_password = generate_random_password()

        service.throttler.tick()
        result = service.adapter.create_share(fs_id, expiry=share_expiry, password=share_password)

        if isinstance(result, str):
            # 分享成功
            service.throttler.on_success()
            share_link = result

            # 组合完整链接
            complete_link = build_link_with_pwd(share_link, share_password)

            # 如果没有标题，使用文件名（去掉扩展名）
            final_title = title if title else remove_file_extension(filename)
            service.log(f"🎉 处理完成: {final_title}")

            return jsonify({
                'success': True,
                'data': {
                    'title': final_title,
                    'share_link': complete_link
                }
            })
        else:
            # 分享失败
            service.throttler.on_failure(result)
            error_msg = f"分享失败 (错误码: {result})"
            service.log(f"❌ {error_msg}")
            return jsonify({
                'success': False,
                'error': error_msg,
                'errno': result
            }), 200  # 返回200，让n8n可以用IF判断

    except Exception as e:
        service.log(f"❌ 处理异常: {str(e)}")
        return jsonify({
            'success': False,
            'error': f'处理异常: {str(e)}'
        }), 500


if __name__ == '__main__':
    print("=" * 50)
    print("百度网盘API服务 - 多账户版")
    print("=" * 50)

    try:
        settings = load_accounts_config()
        configure_accounts(settings)
    except AccountConfigError as e:
        print(f"❌ 账户配置错误: {e}")
        sys.exit(1)

    if accounts_config.default_account:
        print(f"\n正在自动登录默认账户: {accounts_config.default_account}")
        svc = get_service(accounts_config.default_account)
        if svc:
            print(f"✅ 默认账户已登录")
        else:
            print(f"⚠️ 默认账户登录失败，将在首次调用时重试")

    port = int(os.getenv('PORT', 5000))
    host = os.getenv('HOST', '0.0.0.0')

    print(f"\n" + "=" * 50)
    print(f"启动API服务器...")
    print(f"监听地址: {host}:{port}")
    print(f"健康检查: http://{host}:{port}/api/health")
    key = accounts_config.api_secret_key
    if len(key) > 14:
        print(f"API密钥: {key[:10]}...{key[-4:]}")
    else:
        print(f"API密钥: {key}")
    print(f"可用账户: {', '.join(sorted(accounts_config.accounts.keys()))}")
    print("=" * 50 + "\n")

    app.run(host=host, port=port, debug=False)
