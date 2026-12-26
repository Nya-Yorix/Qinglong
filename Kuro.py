"""
cron: 0 3 * * *
name: 库街区签到
new Env('库街区签到')

库街区自动签到

配置（环境变量）：
  KURO_ACCOUNTS=用户名#Token
  兼容别名：KUROBBS_ACCOUNTS、KuroBBS_accounts
  token 内如含 # 号，按第一个 # 分割，其后全部作为 token。

依赖：pip3 install requests pyyaml
"""

import datetime
import logging
import os
import random
import re
import socket
import sys
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

import requests
import yaml

# ---------------------------------------------------------------------------
# 常量：API、请求头、枚举
# ---------------------------------------------------------------------------

CONFIG_FILE_NAME = "kuro_config.yaml"
ACCOUNT_ENV_NAMES = ("KURO_ACCOUNTS", "KUROBBS_ACCOUNTS", "KuroBBS_accounts")

API = {
    "USER_MINE": "https://api.kurobbs.com/user/mineV2",
    "USER_SIGN_IN": "https://api.kurobbs.com/user/signIn",
    "USER_ROLE_LIST": "https://api.kurobbs.com/user/role/findRoleList",
    "FORUM_LIST": "https://api.kurobbs.com/forum/list",
    "FORUM_POST_DETAIL": "https://api.kurobbs.com/forum/getPostDetail",
    "FORUM_LIKE": "https://api.kurobbs.com/forum/like",
    "TASK_PROCESS": "https://api.kurobbs.com/encourage/level/getTaskProcess",
    "TASK_SHARE": "https://api.kurobbs.com/encourage/level/shareTask",
    "GOLD_TOTAL": "https://api.kurobbs.com/encourage/gold/getTotalGold",
    "GAME_SIGN_IN": "https://api.kurobbs.com/encourage/signIn/v2",
    "GAME_SIGN_RECORD": "https://api.kurobbs.com/encourage/signIn/queryRecordV2",
    "GAME_SIGN_INIT": "https://api.kurobbs.com/encourage/signIn/initSignInV2",
    "GAME_REPLENISH_SIGN": "https://api.kurobbs.com/encourage/signIn/repleSigInV2",
}

COMMON_HEADERS = {
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh-Hans;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
}

BBS_HEADERS_TEMPLATE = {
    **COMMON_HEADERS,
    "Host": "api.kurobbs.com",
    "source": "ios",
    "lang": "zh-Hans",
    "User-Agent": "KuroGameBox/48 CFNetwork/1492.0.1 Darwin/23.3.0",
    "channelId": "1",
    "channel": "appstore",
    "version": "2.2.0",
    "model": "iPhone15,2",
    "osVersion": "17.3",
    "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
}

GAME_HEADERS_TEMPLATE = {
    **COMMON_HEADERS,
    "Host": "api.kurobbs.com",
    "Accept": "application/json, text/plain, */*",
    "Sec-Fetch-Site": "same-site",
    "source": "ios",
    "Sec-Fetch-Mode": "cors",
    "Origin": "https://web-static.kurobbs.com",
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_3 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) KuroGameBox/2.2.0"
    ),
}

USER_INFO_HEADERS_TEMPLATE = {
    "osversion": "Android",
    "countrycode": "CN",
    "ip": "10.0.2.233",
    "model": "2211133C",
    "source": "android",
    "lang": "zh-Hans",
    "version": "1.0.9",
    "versioncode": "1090",
    "content-type": "application/x-www-form-urlencoded",
    "accept-encoding": "gzip",
    "user-agent": "okhttp/3.10.0",
}


class ResponseStatus(Enum):
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


class ErrorCode(Enum):
    SUCCESS = 200
    ALREADY_SIGNED = 1511
    USER_INFO_ERROR = 1513
    LOGIN_EXPIRED = 220


class GameType(Enum):
    PGR = "2"  # 战双帕弥什
    WUWA = "3"  # 鸣潮

    @property
    def name_zh(self) -> str:
        return {GameType.PGR: "战双", GameType.WUWA: "鸣潮"}[self]

    @property
    def server_id(self) -> str:
        return {
            GameType.PGR: "1000",
            GameType.WUWA: "76402e5b20be2c39f095a152090afddc",
        }[self]


class TaskType(Enum):
    SIGN_IN = "用户签到"
    VIEW_POSTS = "浏览3篇帖子"
    LIKE_POSTS = "点赞5次"
    SHARE_POST = "分享1次帖子"


class KuroException(Exception):
    pass


class TokenExpiredException(KuroException):
    pass


class UserInfoException(KuroException):
    pass


class NetworkException(KuroException):
    pass


@dataclass
class ApiResponse:
    success: bool
    code: int
    message: str
    data: Optional[Any] = None

    @classmethod
    def from_dict(cls, data: dict) -> "ApiResponse":
        code = data.get("code", 0)
        return cls(
            success=code == ErrorCode.SUCCESS.value,
            code=code,
            message=data.get("msg", ""),
            data=data.get("data"),
        )

    def is_success(self) -> bool:
        return self.success and self.code == ErrorCode.SUCCESS.value


@dataclass
class SignInResult:
    status: ResponseStatus
    message: str
    details: Optional[Dict[str, Any]] = field(default=None)


# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------

logger = logging.getLogger("kuro_signin")


def setup_logger() -> None:
    level_name = os.environ.get("KuroBBS_log_level", "INFO").upper()
    level = {"DEBUG": logging.DEBUG, "ERROR": logging.ERROR}.get(
        level_name, logging.INFO
    )
    logger.setLevel(level)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter(
                "[%(asctime)s] [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
            )
        )
        logger.addHandler(handler)


def log_info(msg: str) -> None:
    logger.info(msg)


def log_debug(msg: str) -> None:
    logger.debug(msg)


def log_error(msg: str) -> None:
    logger.error(msg)


# ---------------------------------------------------------------------------
# 环境变量解析 & kuro_config.yaml 管理
# ---------------------------------------------------------------------------


def mask_token(token: str) -> str:
    if not token:
        return ""
    if len(token) <= 8:
        return "*" * len(token)
    return f"{token[:3]}***{token[-4:]}"


def parse_env_accounts(raw: str) -> List[Dict[str, str]]:
    """解析 用户名#token&用户名2#token2（同时兼容换行分隔）"""
    accounts: List[Dict[str, str]] = []
    for part in re.split(r"[&\n]", raw):
        part = part.strip()
        if not part:
            continue
        if "#" in part:
            name, token = part.split("#", 1)
        else:
            name, token = f"账号{len(accounts) + 1}", part
        name, token = name.strip(), token.strip()
        if name and token:
            accounts.append({"name": name, "token": token})
    return accounts


def get_env_accounts() -> Tuple[Optional[str], List[Dict[str, str]]]:
    for env_name in ACCOUNT_ENV_NAMES:
        raw = os.environ.get(env_name, "").strip()
        if raw:
            return env_name, parse_env_accounts(raw)
    return None, []


def get_config_path() -> str:
    """kuro_config.yaml 固定保存在脚本同目录，不使用环境变量覆盖"""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), CONFIG_FILE_NAME)


def make_entry(name: str, token: str) -> Dict[str, Any]:
    return {
        "name": name,
        "token": token,
        "enable": True,
        "completed": False,
        "auto_reple_sign": True,
        "retry_times": 3,
        "game_info": {
            "distinct_id": "",
            "devcode": "",
            "wwroleId": "",
            "eeeroleId": "",
        },
        "user_info": {"userId": ""},
    }


class ConfigStore:
    """单文件 kuro_config.yaml 读写与同步"""

    def __init__(self, path: str):
        self.path = path
        self.data: Dict[str, Any] = {"accounts": []}
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8-sig") as f:
                loaded = yaml.safe_load(f) or {}
            if not isinstance(loaded, dict):
                raise ValueError("配置文件顶层必须是映射")
            raw_accounts = loaded.get("accounts", [])
            if isinstance(raw_accounts, dict):
                raw_accounts = [
                    {"name": k, "token": v} for k, v in raw_accounts.items()
                ]
            if not isinstance(raw_accounts, list):
                raise ValueError("accounts 必须是列表")
            self.data["accounts"] = [
                {**make_entry(str(a.get("name", "")), str(a.get("token", ""))), **a}
                for a in raw_accounts
                if isinstance(a, dict) and a.get("name") and a.get("token")
            ]
        except Exception as e:
            log_error(f"读取配置文件失败: {e}")

    @property
    def accounts(self) -> List[Dict[str, Any]]:
        return self.data["accounts"]

    def save(self) -> bool:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                f.write("# 由环境变量 KURO_ACCOUNTS 自动生成/同步，多账号保存在同一个文件中\n")
                yaml.safe_dump(
                    self.data,
                    f,
                    allow_unicode=True,
                    default_flow_style=False,
                    sort_keys=False,
                )
            return True
        except Exception as e:
            log_error(f"保存配置文件失败: {e}")
            return False

    def sync_env_accounts(self, env_accounts: List[Dict[str, str]]) -> List[Dict[str, Any]]:
        """以环境变量为准同步账号，同账号同 token 时保留已补全的信息"""
        old = {a["name"]: a for a in self.accounts}
        merged: List[Dict[str, Any]] = []
        for acc in env_accounts:
            entry = make_entry(acc["name"], acc["token"])
            prev = old.get(acc["name"])
            if prev and prev.get("token") == acc["token"]:
                entry["auto_reple_sign"] = prev.get("auto_reple_sign", True)
                entry["retry_times"] = prev.get("retry_times", 3)
                entry["completed"] = bool(prev.get("completed", False))
                if isinstance(prev.get("game_info"), dict):
                    entry["game_info"].update(prev["game_info"])
                if isinstance(prev.get("user_info"), dict):
                    entry["user_info"].update(prev["user_info"])
            merged.append(entry)
        self.data["accounts"] = merged
        self.save()
        return merged

    def find(self, name: str) -> Optional[Dict[str, Any]]:
        for entry in self.accounts:
            if entry.get("name") == name:
                return entry
        return None

    def set_enable(self, name: str, enable: bool) -> None:
        entry = self.find(name)
        if entry is not None:
            entry["enable"] = enable
            self.save()


class Account:
    def __init__(self, entry: Dict[str, Any]):
        self.entry = entry

    @property
    def name(self) -> str:
        return self.entry.get("name", "")

    @property
    def token(self) -> str:
        return str(self.entry.get("token") or "").strip()

    @property
    def enable(self) -> bool:
        return bool(self.entry.get("enable", True))

    @property
    def completed(self) -> bool:
        return bool(self.entry.get("completed", False))

    @property
    def auto_replenish_sign(self) -> bool:
        return bool(self.entry.get("auto_reple_sign", False))

    @property
    def game_info(self) -> Dict[str, Any]:
        if not isinstance(self.entry.get("game_info"), dict):
            self.entry["game_info"] = {}
        return self.entry["game_info"]

    @property
    def user_info(self) -> Dict[str, Any]:
        if not isinstance(self.entry.get("user_info"), dict):
            self.entry["user_info"] = {}
        return self.entry["user_info"]

    def get_game_role_id(self, game_type: str) -> Optional[str]:
        key = {"3": "wwroleId", "2": "eeeroleId"}.get(game_type)
        return self.game_info.get(key) if key else None

    def get_user_id(self) -> Optional[str]:
        return self.user_info.get("userId")

    def get_devcode(self) -> Optional[str]:
        return self.game_info.get("devcode")

    def get_distinct_id(self) -> Optional[str]:
        return self.game_info.get("distinct_id")

    def get_max_retries(self) -> int:
        try:
            value = int(self.entry.get("retry_times", 3))
            return value if value >= 1 else 1
        except Exception:
            return 3


# ---------------------------------------------------------------------------
# HTTP 客户端
# ---------------------------------------------------------------------------


def get_ip_address() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except socket.error:
        return "127.0.0.1"
    finally:
        s.close()


def random_delay(min_seconds: int = 5, max_seconds: int = 15) -> None:
    delay = random.uniform(min_seconds, max_seconds)
    log_info(f"将在 {delay:.2f} 秒后重试...")
    time.sleep(delay)


class KuroHttpClient:
    def __init__(self, token: str, devcode: str = "", distinct_id: str = "", timeout: int = 30):
        self.token = token
        self.devcode = devcode or ""
        self.distinct_id = distinct_id or ""
        self.timeout = timeout
        self.ip = get_ip_address()
        self.session = requests.Session()

    def _request(
        self,
        method: str,
        url: str,
        headers: Dict[str, str],
        data: Optional[Dict[str, Any]] = None,
        raise_on_error: bool = True,
    ) -> ApiResponse:
        try:
            log_debug(f"请求 {method} {url}")
            response = self.session.request(
                method=method, url=url, headers=headers, data=data, timeout=self.timeout
            )
            response.raise_for_status()
            log_debug(f"响应: {response.text}")
            result = ApiResponse.from_dict(response.json())
            if not result.is_success():
                log_debug(f"响应非成功码 {result.code}: {result.message}")
            return result
        except requests.RequestException as e:
            error_msg = f"网络请求失败: {e}"
            log_error(error_msg)
            if raise_on_error:
                raise NetworkException(error_msg)
            return ApiResponse(success=False, code=-1, message=error_msg)
        except Exception as e:
            error_msg = f"未知错误: {e}"
            log_error(error_msg)
            if raise_on_error:
                raise NetworkException(error_msg)
            return ApiResponse(success=False, code=-1, message=error_msg)

    def bbs_post(self, url: str, data: Optional[Dict[str, Any]] = None) -> ApiResponse:
        headers = BBS_HEADERS_TEMPLATE.copy()
        headers.update(
            {
                "Cookie": f"user_token={self.token}",
                "Ip": self.ip,
                "distinct_id": self.distinct_id,
                "devCode": self.devcode,
                "token": self.token,
            }
        )
        return self._request("POST", url, headers, data)

    def game_post(self, url: str, data: Optional[Dict[str, Any]] = None) -> ApiResponse:
        headers = GAME_HEADERS_TEMPLATE.copy()
        headers.update(
            {
                "devCode": (
                    f"{self.ip}, Mozilla/5.0 (iPhone; CPU iPhone OS 17_3 like Mac OS X) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) KuroGameBox/2.2.0"
                ),
                "token": self.token,
            }
        )
        return self._request("POST", url, headers, data)

    def user_info_post(self, url: str, data: Optional[Dict[str, Any]] = None) -> ApiResponse:
        headers = USER_INFO_HEADERS_TEMPLATE.copy()
        headers.update(
            {
                "devcode": self.devcode,
                "distinct_id": self.distinct_id,
                "token": self.token,
            }
        )
        return self._request("POST", url, headers, data)


def raise_for_api_error(response: ApiResponse, prefix: str) -> None:
    if response.code == ErrorCode.LOGIN_EXPIRED.value:
        raise TokenExpiredException(f"{prefix}：登录已过期，请重新登录")
    if response.code == ErrorCode.USER_INFO_ERROR.value:
        raise UserInfoException(f"{prefix}：用户信息异常")


# ---------------------------------------------------------------------------
# 配置补全（获取 userId / 角色 ID）
# ---------------------------------------------------------------------------


def ensure_device_info(account: Account, store: ConfigStore) -> None:
    changed = False
    if not account.get_devcode():
        account.game_info["devcode"] = str(uuid.uuid4())
        changed = True
    if not account.get_distinct_id():
        account.game_info["distinct_id"] = str(uuid.uuid4())
        changed = True
    if changed:
        store.save()


def get_user_info_by_token(client: KuroHttpClient) -> Optional[str]:
    response = client.user_info_post(API["USER_MINE"])
    raise_for_api_error(response, "获取用户信息")
    if response.is_success() and response.data:
        data = response.data
        mine = data.get("mine", {}) if isinstance(data, dict) else {}
        user_id = mine.get("userId") or (data.get("userId") if isinstance(data, dict) else None)
        if user_id:
            log_info(f"获取用户信息成功，用户ID: {user_id}")
            return str(user_id)
    log_error(f"获取用户信息失败: {response.message}")
    return None


def get_game_user_id(client: KuroHttpClient, game_id: int) -> Optional[str]:
    response = client.user_info_post(
        API["USER_ROLE_LIST"], data={"gameId": str(game_id)}
    )
    raise_for_api_error(response, "获取游戏角色列表")
    if response.is_success() and response.data:
        roles = response.data
        if isinstance(roles, dict):
            roles = roles.get("roleList") or roles.get("list") or []
        if isinstance(roles, list) and roles and isinstance(roles[0], dict):
            role_id = roles[0].get("roleId")
            if role_id:
                log_info(f"获取游戏 {game_id} 角色ID成功: {role_id}")
                return str(role_id)
    log_error(f"获取绑定游戏账号列表失败: {response.message}")
    return None


def fill_config(client: KuroHttpClient, account: Account, store: ConfigStore) -> bool:
    """补全 userId / 鸣潮角色ID / 战双角色ID，并写回 kuro_config.yaml"""
    user_id = get_user_info_by_token(client)
    if not user_id:
        log_error(f"{account.name} 获取用户ID失败")
        return False
    account.user_info["userId"] = user_id

    for game_id, key in ((3, "wwroleId"), (2, "eeeroleId")):
        role_id = get_game_user_id(client, game_id)
        if role_id:
            account.game_info[key] = role_id

    account.entry["completed"] = True
    if not store.save():
        return False
    log_info(f"{account.name} 配置已补全并写入 {store.path}")
    return True


# ---------------------------------------------------------------------------
# 游戏签到
# ---------------------------------------------------------------------------


def get_sign_reward(client: KuroHttpClient, game_type: GameType, role_id: str, user_id: str) -> Optional[str]:
    data = {
        "gameId": game_type.value,
        "serverId": game_type.server_id,
        "roleId": role_id,
        "userId": user_id,
    }
    response = client.game_post(API["GAME_SIGN_RECORD"], data)
    if response.is_success() and isinstance(response.data, list) and response.data:
        if isinstance(response.data[0], dict):
            return response.data[0].get("goodsName", "未知奖励")
    log_debug(f"获取签到奖励失败: {response.message}")
    return None


def check_replenish_count(client: KuroHttpClient, game_type: GameType, role_id: str, user_id: str) -> int:
    data = {
        "gameId": game_type.value,
        "serverId": game_type.server_id,
        "roleId": role_id,
        "userId": user_id,
    }
    response = client.game_post(API["GAME_SIGN_INIT"], data)
    raise_for_api_error(response, "检查补签")
    if response.is_success() and isinstance(response.data, dict):
        count = response.data.get("omissionNum", 0)
        log_info(f"{game_type.name_zh} 可补签天数: {count}")
        try:
            return int(count)
        except Exception:
            return 0
    return 0


def replenish_sign(
    client: KuroHttpClient, game_type: GameType, role_id: str, user_id: str, month: str
) -> SignInResult:
    data = {
        "gameId": game_type.value,
        "serverId": game_type.server_id,
        "roleId": role_id,
        "userId": user_id,
        "reqMonth": month,
    }
    log_info(f"{game_type.name_zh} 开始补签")
    response = client.game_post(API["GAME_REPLENISH_SIGN"], data)
    raise_for_api_error(response, "补签")
    if response.code == ErrorCode.SUCCESS.value:
        reward = get_sign_reward(client, game_type, role_id, user_id)
        message = f"{game_type.name_zh} 补签成功"
        if reward:
            message += f"，补签奖励: {reward}"
        log_info(message)
        return SignInResult(ResponseStatus.SUCCESS, message)
    message = f"{game_type.name_zh} 补签失败: {response.message}"
    log_error(message)
    return SignInResult(ResponseStatus.FAILED, message)


def game_sign_in(
    client: KuroHttpClient,
    game_type: GameType,
    role_id: str,
    user_id: str,
    month: str,
    auto_replenish: bool,
) -> SignInResult:
    data = {
        "gameId": game_type.value,
        "serverId": game_type.server_id,
        "roleId": role_id,
        "userId": user_id,
        "reqMonth": month,
    }
    log_info(f"{game_type.name_zh} 开始签到")
    response = client.game_post(API["GAME_SIGN_IN"], data)
    raise_for_api_error(response, f"{game_type.name_zh} 签到")

    if response.code in (ErrorCode.SUCCESS.value, ErrorCode.ALREADY_SIGNED.value):
        reward = get_sign_reward(client, game_type, role_id, user_id)
        prefix = "签到成功" if response.code == ErrorCode.SUCCESS.value else "今天已签到"
        message = f"{game_type.name_zh} {prefix}"
        if reward:
            message += f"，签到奖励: {reward}"
        log_info(message)
        result = SignInResult(ResponseStatus.SUCCESS, message)
    else:
        message = f"{game_type.name_zh} 签到失败: {response.message} (代码: {response.code})"
        log_error(message)
        return SignInResult(ResponseStatus.FAILED, message)

    if auto_replenish and result.status == ResponseStatus.SUCCESS:
        omission = check_replenish_count(client, game_type, role_id, user_id)
        if omission > 0:
            rep = replenish_sign(client, game_type, role_id, user_id, month)
            result.message += f"\n{rep.message}"
            if rep.status == ResponseStatus.FAILED:
                result.status = ResponseStatus.FAILED
    return result


# ---------------------------------------------------------------------------
# 论坛每日任务
# ---------------------------------------------------------------------------


def forum_get_list(client: KuroHttpClient) -> Optional[List[dict]]:
    data = {
        "forumId": "9",
        "gameId": "3",
        "pageIndex": "1",
        "pageSize": "20",
        "searchType": "3",
        "timeType": "0",
    }
    response = client.bbs_post(API["FORUM_LIST"], data)
    if response.is_success() and isinstance(response.data, dict):
        posts = response.data.get("postList", [])
        log_info(f"成功获取帖子列表，共 {len(posts)} 篇")
        return posts
    log_error(f"获取帖子列表失败: {response.message}")
    return None


def forum_get_post_detail(client: KuroHttpClient, post_id: str) -> bool:
    data = {"isOnlyPublisher": "0", "postId": post_id, "showOrderTyper": "2"}
    response = client.bbs_post(API["FORUM_POST_DETAIL"], data)
    if response.is_success():
        log_debug(f"成功浏览帖子，帖子ID: {post_id}")
        return True
    log_error(f"浏览帖子失败，帖子ID: {post_id}, 错误: {response.message}")
    return False


def forum_like_post(client: KuroHttpClient, post_id: str, user_id: str) -> bool:
    data = {
        "forumId": 11,
        "gameId": 3,
        "likeType": 1,
        "operateType": 1,
        "postCommentId": "",
        "postCommentReplyId": "",
        "postId": post_id,
        "postType": 1,
        "toUserId": user_id,
    }
    response = client.bbs_post(API["FORUM_LIKE"], data)
    if response.is_success():
        log_debug(f"成功点赞帖子，帖子ID: {post_id}")
        return True
    log_error(f"点赞帖子失败，帖子ID: {post_id}, 错误: {response.message}")
    return False


def forum_share_post(client: KuroHttpClient) -> bool:
    response = client.bbs_post(API["TASK_SHARE"], {"gameId": 3})
    if response.is_success():
        log_info("成功分享帖子")
        return True
    log_error(f"分享帖子失败: {response.message}")
    return False


def forum_sign_in(client: KuroHttpClient) -> bool:
    response = client.bbs_post(API["USER_SIGN_IN"], {"gameId": "2"})
    if response.is_success() or response.code == ErrorCode.ALREADY_SIGNED.value:
        log_info("论坛签到成功")
        return True
    raise_for_api_error(response, "论坛签到")
    log_error(f"论坛签到失败: {response.message}")
    return False


def forum_get_task_list(client: KuroHttpClient) -> Optional[List[dict]]:
    response = client.bbs_post(API["TASK_PROCESS"], {"gameId": "0"})
    raise_for_api_error(response, "获取任务列表")
    if response.is_success() and isinstance(response.data, dict):
        tasks = response.data.get("dailyTask", [])
        log_info(f"成功获取任务列表，共 {len(tasks)} 个任务")
        return tasks
    log_error(f"获取任务列表失败: {response.message}")
    return None


def forum_get_total_gold(client: KuroHttpClient) -> Optional[int]:
    response = client.bbs_post(API["GOLD_TOTAL"])
    if response.is_success() and isinstance(response.data, dict):
        return response.data.get("goldNum", 0)
    return None


def do_forum_task(client: KuroHttpClient, remark: str) -> Tuple[bool, str]:
    if remark == TaskType.SIGN_IN.value:
        ok = forum_sign_in(client)
        return ok, "签到成功" if ok else "签到失败"

    if remark == TaskType.VIEW_POSTS.value:
        posts = forum_get_list(client)
        if not posts:
            return False, "获取帖子列表失败"
        target = min(3, len(posts))
        count = 0
        for post in posts[:target]:
            if forum_get_post_detail(client, post["postId"]):
                count += 1
            time.sleep(1)
        return (count >= target and count > 0), f"已浏览 {count}/{target} 篇帖子"

    if remark == TaskType.LIKE_POSTS.value:
        posts = forum_get_list(client)
        if not posts:
            return False, "获取帖子列表失败"
        target = min(5, len(posts))
        count = 0
        for post in posts[:target]:
            if forum_like_post(client, post["postId"], post["userId"]):
                count += 1
            time.sleep(1)
        return (count >= target and count > 0), f"已点赞 {count}/{target} 次"

    if remark == TaskType.SHARE_POST.value:
        ok = forum_share_post(client)
        return ok, "分享成功" if ok else "分享失败"

    return True, f"未知任务: {remark}"


def forum_execute_tasks(client: KuroHttpClient) -> SignInResult:
    log_info("开始执行论坛每日任务")
    messages: List[str] = []
    task_failed = False

    tasks = forum_get_task_list(client)
    if tasks is None:
        return SignInResult(ResponseStatus.FAILED, "获取任务列表失败")

    for task in tasks:
        try:
            if int(task.get("process", 0)) == 1:
                continue
        except Exception:
            pass
        remark = task.get("remark", "")
        log_info(f"开始处理任务: {remark}")

        if remark in (
            TaskType.SIGN_IN.value,
            TaskType.VIEW_POSTS.value,
            TaskType.LIKE_POSTS.value,
            TaskType.SHARE_POST.value,
        ):
            ok, text = do_forum_task(client, remark)
            messages.append(f"{remark}: {text}")
            if not ok:
                task_failed = True
        time.sleep(1)

    tasks = forum_get_task_list(client)
    if tasks is not None:
        gain_gold = sum(
            task.get("gainGold", 0)
            for task in tasks
            if task.get("process") == 1
        )
        summary = f"今日任务已完成，总计获取金币: {gain_gold}"
        total_gold = forum_get_total_gold(client)
        if total_gold is not None:
            summary += f"；现在剩余：{total_gold} 金币"
        messages.append(summary)
        log_info(summary)

    result_message = "\n".join(messages)
    log_info("论坛签到流程完成")
    status = ResponseStatus.FAILED if task_failed else ResponseStatus.SUCCESS
    return SignInResult(status, result_message)


# ---------------------------------------------------------------------------
# 签到调度
# ---------------------------------------------------------------------------


def run_account(account: Account, store: ConfigStore) -> Tuple[ResponseStatus, List[str]]:
    name = account.name
    messages: List[str] = []

    if not account.enable:
        msg = f"{name} 已禁用，跳过签到"
        log_info(msg)
        return ResponseStatus.SKIPPED, [msg]

    if not account.token:
        msg = f"{name} 的 token 为空，签到失败"
        log_error(msg)
        store.set_enable(name, False)
        return ResponseStatus.FAILED, [msg]

    max_retries = account.get_max_retries()
    retry_count = 0

    while retry_count <= max_retries:
        messages = [f"{name} 签到开始" if retry_count == 0 else f"{name} 签到重试 (第 {retry_count}/{max_retries} 次)"]

        try:
            ensure_device_info(account, store)
            client = KuroHttpClient(
                token=account.token,
                devcode=account.get_devcode() or "",
                distinct_id=account.get_distinct_id() or "",
            )

            if not account.completed:
                log_info(f"{name} 配置不完整，开始补全")
                if not fill_config(client, account, store):
                    msg = f"{name} 配置补全失败，签到失败"
                    log_error(msg)
                    return ResponseStatus.FAILED, messages + [msg]
                client = KuroHttpClient(
                    token=account.token,
                    devcode=account.get_devcode() or "",
                    distinct_id=account.get_distinct_id() or "",
                )

            current_month = datetime.datetime.now().strftime("%m")
            user_id = account.get_user_id() or ""
            sub_failed = False

            wuwa_role_id = account.get_game_role_id("3")
            if wuwa_role_id:
                result = game_sign_in(
                    client, GameType.WUWA, wuwa_role_id, user_id,
                    current_month, account.auto_replenish_sign,
                )
                messages.append(result.message)
                if result.status == ResponseStatus.FAILED:
                    sub_failed = True

            pgr_role_id = account.get_game_role_id("2")
            if pgr_role_id:
                result = game_sign_in(
                    client, GameType.PGR, pgr_role_id, user_id,
                    current_month, account.auto_replenish_sign,
                )
                messages.append(result.message)
                if result.status == ResponseStatus.FAILED:
                    sub_failed = True

            forum_result = forum_execute_tasks(client)
            messages.append(forum_result.message)
            if forum_result.status == ResponseStatus.FAILED:
                sub_failed = True

            if sub_failed:
                msg = f"{name} 存在签到失败的任务"
                log_error(msg)
                return ResponseStatus.FAILED, messages + [msg]

            messages.append(f"{name} 签到结束")
            log_info(f"{name} 签到完成")
            return ResponseStatus.SUCCESS, messages

        except TokenExpiredException as e:
            msg = f"{name} 登录已过期，已自动禁用: {e}"
            log_error(msg)
            store.set_enable(name, False)
            return ResponseStatus.FAILED, messages + [msg]

        except UserInfoException as e:
            msg = f"{name} 用户信息异常，已自动禁用: {e}"
            log_error(msg)
            store.set_enable(name, False)
            return ResponseStatus.FAILED, messages + [msg]

        except Exception as e:
            msg = f"{name} 签到失败: {e}"
            log_error(msg)
            messages.append(msg)
            retry_count += 1
            if retry_count <= max_retries:
                log_info(f"{name} 将在随机延迟后进行第 {retry_count}/{max_retries} 次重试")
                random_delay()
                continue
            messages.append(f"{name} 重试 {max_retries} 次后仍然失败，放弃签到")
            return ResponseStatus.FAILED, messages


def main() -> str:
    setup_logger()
    log_info("=" * 50)
    log_info("库街区自动签到启动（单文件版，无提醒推送）")
    log_info("=" * 50)

    config_path = get_config_path()
    store = ConfigStore(config_path)
    env_name, env_accounts = get_env_accounts()

    if env_accounts:
        entries = store.sync_env_accounts(env_accounts)
        log_info(f"已从环境变量 {env_name} 读取 {len(env_accounts)} 个账号")
    else:
        entries = store.accounts
        if entries:
            log_info(f"环境变量未设置，使用已有配置文件中的 {len(entries)} 个账号")
        else:
            log_error(
                f"未配置账号，请设置环境变量 {ACCOUNT_ENV_NAMES[0]}=用户名#token"
                "（多账号用 & 连接）"
            )
            return "运行失败"

    log_info(f"配置文件: {config_path}")
    for i, entry in enumerate(entries, 1):
        log_info(
            f"  账号 {i}: {entry['name']} (token: {mask_token(str(entry['token']))})"
        )

    success_users: List[str] = []
    failed_users: List[str] = []
    skipped_users: List[str] = []

    for idx, entry in enumerate(entries, 1):
        if idx > 1:
            time.sleep(1)
        status, messages = run_account(Account(entry), store)
        for msg in messages:
            log_info(f"[{entry['name']}] {msg}")
        if status == ResponseStatus.SUCCESS:
            success_users.append(entry["name"])
        elif status == ResponseStatus.FAILED:
            failed_users.append(entry["name"])
        else:
            skipped_users.append(entry["name"])

    log_info("=" * 50)
    log_info(f"签到成功: {', '.join(success_users) if success_users else '无'}")
    log_info(f"签到失败: {', '.join(failed_users) if failed_users else '无'}")
    if skipped_users:
        log_info(f"跳过: {', '.join(skipped_users)}")
    log_info("=" * 50)

    return "运行失败" if failed_users else "运行成功"


if __name__ == "__main__":
    result = main()
    print(result)
    sys.exit(0 if result == "运行成功" else 1)
