"""QQ Bot WebSocket 连接管理"""
import asyncio
import json
import websockets
from dataclasses import dataclass
from typing import Callable, Any

# QQ Bot Intents
INTENTS = {
    "GUILDS": 1 << 0,
    "GUILD_MEMBERS": 1 << 1,
    "PUBLIC_GUILD_MESSAGES": 1 << 30,
    "DIRECT_MESSAGE": 1 << 12,
    "GROUP_AND_C2C": 1 << 25,
}

# Opcode 定义
OP_DISPATCH = 0
OP_HEARTBEAT = 1
OP_IDENTIFY = 2
OP_RESUME = 6
OP_RECONNECT = 7
OP_INVALID_SESSION = 9
OP_HELLO = 10
OP_HEARTBEAT_ACK = 11


@dataclass
class GatewayState:
    session_id: str | None = None
    last_seq: int | None = None
    heartbeat_interval: int = 45000
    connected: bool = False


class QQWebSocket:
    """QQ Bot WebSocket 连接管理"""
    
    def __init__(
        self,
        app_id: str,
        token: str,
        on_message: Callable[[dict], Any] | None = None,
        log: Callable[[str], None] | None = None
    ):
        self.app_id = app_id
        self.token = token
        self.on_message = on_message
        self.log = log or print
        self.state = GatewayState()
        self._ws: Any = None
        self._heartbeat_task: asyncio.Task | None = None
        self._running = False
    
    async def connect(self, gateway_url: str):
        """连接 WebSocket"""
        self._running = True
        
        while self._running:
            try:
                async with websockets.connect(gateway_url) as ws:
                    self._ws = ws
                    self.state.connected = True
                    self.log(f"[QQGateway] Connected to {gateway_url}")
                    
                    async for message in ws:
                        await self._handle_message(json.loads(message))
                        
            except websockets.ConnectionClosed as e:
                self.log(f"[QQGateway] Connection closed: {e}")
                self.state.connected = False
                if self._running:
                    await asyncio.sleep(5)  # 重连延迟
            except Exception as e:
                self.log(f"[QQGateway] Error: {e}")
                self.state.connected = False
                if self._running:
                    await asyncio.sleep(5)
    
    async def _handle_message(self, payload: dict):
        """处理 WebSocket 消息"""
        op = payload.get("op")
        d = payload.get("d")
        t = payload.get("t")
        s = payload.get("s")
        
        if s:
            self.state.last_seq = s
        
        if op == OP_HELLO:
            # 收到 Hello，发送鉴权
            self.state.heartbeat_interval = d.get("heartbeat_interval", 45000)
            await self._identify()
            self._start_heartbeat()
            
        elif op == OP_DISPATCH:
            # 事件分发
            if t == "READY":
                self.state.session_id = d.get("session_id")
                self.log(f"[QQGateway] Ready! session_id={self.state.session_id}")
            elif t == "C2C_MESSAGE_CREATE":
                # 私聊消息
                await self._dispatch_message("c2c", d)
            elif t == "GROUP_AT_MESSAGE_CREATE":
                # 群消息
                await self._dispatch_message("group", d)
                
        elif op == OP_HEARTBEAT_ACK:
            pass  # 心跳确认
            
        elif op == OP_RECONNECT:
            self.log("[QQGateway] Server requested reconnect")
            await self._ws.close()
            
        elif op == OP_INVALID_SESSION:
            self.log("[QQGateway] Invalid session, re-identifying")
            self.state.session_id = None
            await self._identify()
    
    async def _identify(self):
        """发送鉴权"""
        intents = INTENTS["PUBLIC_GUILD_MESSAGES"] | INTENTS["GROUP_AND_C2C"]
        
        payload = {
            "op": OP_IDENTIFY,
            "d": {
                "token": f"QQBot {self.token}",
                "intents": intents,
                "shard": [0, 1],
            }
        }
        await self._ws.send(json.dumps(payload))
        self.log("[QQGateway] Identify sent")
    
    def _start_heartbeat(self):
        """启动心跳"""
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
    
    async def _heartbeat_loop(self):
        """心跳循环"""
        interval = self.state.heartbeat_interval / 1000
        while self._running and self.state.connected:
            await asyncio.sleep(interval)
            if self._ws and self.state.connected:
                payload = {"op": OP_HEARTBEAT, "d": self.state.last_seq}
                try:
                    await self._ws.send(json.dumps(payload))
                except Exception as e:
                    self.log(f"[QQGateway] Heartbeat failed: {e}")
    
    async def _dispatch_message(self, msg_type: str, data: dict):
        """分发消息到回调"""
        if not self.on_message:
            return

        # 调试：打印原始数据，看看语音消息长什么样
        self.log(f"[QQGateway] Raw message data keys: {list(data.keys())}")
        if "attachments" in data:
            self.log(f"[QQGateway] Attachments: {data['attachments']}")

        # 提取附件（包括语音）
        attachments = data.get("attachments", [])

        event = {
            "type": msg_type,
            "sender_id": data.get("author", {}).get("user_openid") or data.get("author", {}).get("id"),
            "content": data.get("content", ""),
            "message_id": data.get("id"),
            "timestamp": data.get("timestamp"),
            "group_openid": data.get("group_openid"),
            "attachments": attachments,
            "raw_data": data,  # 保留原始数据用于调试
        }
        
        try:
            await self.on_message(event)
        except Exception as e:
            self.log(f"[QQGateway] Message handler error: {e}")
    
    async def stop(self):
        """停止 Gateway"""
        self._running = False
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
        if self._ws:
            await self._ws.close()
