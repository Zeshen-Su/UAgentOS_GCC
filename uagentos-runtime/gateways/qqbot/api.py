"""QQ Bot API 封装"""
import httpx
import time
from dataclasses import dataclass

API_BASE = "https://api.sgroup.qq.com"
TOKEN_URL = "https://bots.qq.com/app/getAppAccessToken"


@dataclass
class TokenCache:
    token: str
    expires_at: float


_token_cache: TokenCache | None = None


async def get_access_token(app_id: str, client_secret: str) -> str:
    """获取 AccessToken（带缓存）"""
    global _token_cache

    if _token_cache and time.time() < _token_cache.expires_at - 300:
        return _token_cache.token

    async with httpx.AsyncClient() as client:
        resp = await client.post(TOKEN_URL, json={
            "appId": app_id,
            "clientSecret": client_secret
        })
        data = resp.json()
    
    if "access_token" not in data:
        raise RuntimeError(f"Failed to get access_token: {data}")
    
    expires_in = int(data.get("expires_in", 7200))
    _token_cache = TokenCache(
        token=data["access_token"],
        expires_at=time.time() + expires_in
    )
    return _token_cache.token


async def get_gateway_url(token: str) -> str:
    """获取 WebSocket Gateway URL"""
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(
            f"{API_BASE}/gateway",
            headers={"Authorization": f"QQBot {token}"}
        )
        data = resp.json()

    if "url" not in data:
        print(f"[QQBot API] Gateway response: {data}")
        raise RuntimeError(f"获取 Gateway URL 失败: {data}")

    return data["url"]


async def send_c2c_message(token: str, user_openid: str, content: str, msg_id: str | None = None) -> dict:
    """发送 C2C 私聊消息"""
    payload = {
        "content": content,
        "msg_type": 0,  # 文本消息
    }
    if msg_id:
        payload["msg_id"] = msg_id
    
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/v2/users/{user_openid}/messages",
            headers={
                "Authorization": f"QQBot {token}",
                "Content-Type": "application/json"
            },
            json=payload
        )
        return resp.json()


async def send_group_message(token: str, group_openid: str, content: str, msg_id: str | None = None) -> dict:
    """发送群消息"""
    payload = {
        "content": content,
        "msg_type": 0,
    }
    if msg_id:
        payload["msg_id"] = msg_id
    
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/v2/groups/{group_openid}/messages",
            headers={
                "Authorization": f"QQBot {token}",
                "Content-Type": "application/json"
            },
            json=payload
        )
        return resp.json()


# ============ 富媒体消息支持 ============

class MediaFileType:
    IMAGE = 1
    VIDEO = 2
    VOICE = 3
    FILE = 4


async def upload_c2c_media(
    token: str,
    openid: str,
    file_type: int,
    url: str | None = None,
    file_data: str | None = None
) -> dict:
    """上传媒体文件到 C2C 单聊"""
    if not url and not file_data:
        raise ValueError("url 或 file_data 至少提供一个")
    
    payload: dict = {"file_type": file_type, "srv_send_msg": False}
    if url:
        payload["url"] = url
    else:
        payload["file_data"] = file_data
    
    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.post(
            f"{API_BASE}/v2/users/{openid}/files",
            headers={
                "Authorization": f"QQBot {token}",
                "Content-Type": "application/json"
            },
            json=payload
        )
        return resp.json()


async def upload_group_media(
    token: str,
    group_openid: str,
    file_type: int,
    url: str | None = None,
    file_data: str | None = None
) -> dict:
    """上传媒体文件到群聊"""
    if not url and not file_data:
        raise ValueError("url 或 file_data 至少提供一个")
    
    payload: dict = {"file_type": file_type, "srv_send_msg": False}
    if url:
        payload["url"] = url
    else:
        payload["file_data"] = file_data
    
    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.post(
            f"{API_BASE}/v2/groups/{group_openid}/files",
            headers={
                "Authorization": f"QQBot {token}",
                "Content-Type": "application/json"
            },
            json=payload
        )
        return resp.json()


async def send_c2c_image_message(
    token: str,
    openid: str,
    image_url: str,
    msg_id: str | None = None,
    content: str | None = None
) -> dict:
    """发送 C2C 图片消息（封装上传+发送）
    
    Args:
        image_url: 公网 URL 或 Base64 Data URL (data:image/png;base64,xxx)
    """
    # 解析 Base64 Data URL
    if image_url.startswith("data:"):
        import re
        match = re.match(r"^data:[^;]+;base64,(.+)$", image_url)
        if not match:
            raise ValueError("Invalid Base64 Data URL")
        upload_resp = await upload_c2c_media(token, openid, MediaFileType.IMAGE, file_data=match.group(1))
    else:
        upload_resp = await upload_c2c_media(token, openid, MediaFileType.IMAGE, url=image_url)
    
    file_info = upload_resp.get("file_info")
    if not file_info:
        raise RuntimeError(f"上传失败: {upload_resp}")
    
    # 发送富媒体消息
    payload: dict = {"msg_type": 7, "media": {"file_info": file_info}}
    if msg_id:
        payload["msg_id"] = msg_id
    if content:
        payload["content"] = content
    
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/v2/users/{openid}/messages",
            headers={
                "Authorization": f"QQBot {token}",
                "Content-Type": "application/json"
            },
            json=payload
        )
        return resp.json()


async def send_group_image_message(
    token: str,
    group_openid: str,
    image_url: str,
    msg_id: str | None = None,
    content: str | None = None
) -> dict:
    """发送群图片消息"""
    if image_url.startswith("data:"):
        import re
        match = re.match(r"^data:[^;]+;base64,(.+)$", image_url)
        if not match:
            raise ValueError("Invalid Base64 Data URL")
        upload_resp = await upload_group_media(token, group_openid, MediaFileType.IMAGE, file_data=match.group(1))
    else:
        upload_resp = await upload_group_media(token, group_openid, MediaFileType.IMAGE, url=image_url)
    
    file_info = upload_resp.get("file_info")
    if not file_info:
        raise RuntimeError(f"上传失败: {upload_resp}")
    
    payload: dict = {"msg_type": 7, "media": {"file_info": file_info}}
    if msg_id:
        payload["msg_id"] = msg_id
    if content:
        payload["content"] = content
    
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/v2/groups/{group_openid}/messages",
            headers={
                "Authorization": f"QQBot {token}",
                "Content-Type": "application/json"
            },
            json=payload
        )
        return resp.json()

