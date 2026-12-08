"""QQBot Gateway - QQ 消息渠道"""
import asyncio
import re
import threading
from modules.base import Module
from gateways.qqbot.api import (
    get_access_token, get_gateway_url,
    send_c2c_message, send_group_message,
    send_c2c_image_message, send_group_image_message
)
from gateways.qqbot.websocket import QQWebSocket
from gateways.base import ChannelInterface, InboundMessage


class QQBotGateway(Module, ChannelInterface):
    """QQ Bot 消息渠道 Gateway
    
    实现 ChannelInterface，启动时注册到 Gateway。
    收到消息 → 发给 Gateway → Gateway 调用 Kernel → 返回回复 → 发回 QQ
    """

    def __init__(self, config=None, module_dir=None):
        super().__init__(config, module_dir)
        self._ws: QQWebSocket | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._token: str | None = None

    @property
    def id(self) -> str:
        return "qqbot"
    
    @property
    def channel_id(self) -> str:
        """ChannelInterface 实现"""
        return "qqbot"

    def initialize(self, kernel) -> None:
        super().initialize(kernel)
        self.app_id = self.config.get("app_id")
        self.client_secret = self.config.get("client_secret")
        self.target_role = kernel.active_role or "assistant"

    def start(self) -> None:
        """启动并注册到 Gateway"""
        if not self.app_id or not self.client_secret:
            print("[QQBotPlugin] Skipped: missing credentials")
            return
        
        super().start()
        print(f"[QQBotPlugin] Serving role: {self.target_role}")
        
        # 注册到 Gateway
        if self.kernel:
            self.kernel.gateway.register_channel(self)
        
        self._thread = threading.Thread(target=self._run_async_loop, daemon=True)
        self._thread.start()

    def _run_async_loop(self):
        """在独立线程运行异步事件循环"""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._start_ws())
        except Exception as e:
            print(f"[QQBotPlugin] Loop error: {e}")
        finally:
            self._loop.close()

    async def _start_ws(self):
        """启动 WebSocket 连接"""
        print(f"[QQBotPlugin] Starting... app_id={self.app_id}")
        
        self._token = await get_access_token(self.app_id, self.client_secret)
        print("[QQBotPlugin] Access token obtained")
        
        ws_url = await get_gateway_url(self._token)
        print(f"[QQBotPlugin] WebSocket URL: {ws_url}")
        
        self._ws = QQWebSocket(
            app_id=self.app_id,
            token=self._token,
            on_message=self._handle_message,
            log=lambda msg: print(msg)
        )
        
        await self._ws.connect(ws_url)

    async def _handle_message(self, event: dict):
        """处理收到的 QQ 消息，通过 Gateway 分发"""
        sender_id = event.get("sender_id")
        content = event.get("content", "").strip()
        message_id = event.get("message_id")
        msg_type = event.get("type")
        group_openid = event.get("group_openid")
        attachments = event.get("attachments", [])

        # 处理语音附件 - QQ已提供ASR结果，直接使用
        for att in attachments:
            content_type = att.get("content_type", "")
            if content_type == "voice":
                # QQ自带的语音识别结果
                asr_text = att.get("asr_refer_text", "")
                if asr_text:
                    content = asr_text
                    print(f"[QQBotPlugin] 语音识别(QQ ASR): {asr_text}")
                    break

        if not content:
            return

        print(f"[QQBotPlugin] Message from {sender_id}: {content[:50]}")
        
        # 通过 Gateway 获取回复（异步，因为我们已在 event loop 中）
        if self.kernel:
            message = InboundMessage(
                sender_id=sender_id,
                content=content,
                target_role=self.kernel.active_role,  # 动态获取当前活跃角色
                metadata={"msg_type": msg_type, "group_openid": group_openid}
            )
            reply = await self.kernel.gateway.aon_message(self.channel_id, message)
            
            # 发送回复
            await self._send_reply(msg_type, sender_id, group_openid, reply, message_id)

    async def send(self, recipient: str, content: str) -> None:
        """ChannelInterface 实现 - 主动发送消息"""
        if self._token:
            await send_c2c_message(self._token, recipient, content)

    @staticmethod
    def _split_followups(content: str) -> list[tuple[float, str]]:
        """Split scripted multi-message replies.

        Syntax:
        - plain first message
        - `[[FOLLOWUP:1.8]]second message`
        - multiple followups are allowed
        """
        marker = re.compile(r"\[\[FOLLOWUP:(\d+(?:\.\d+)?)\]\]")
        parts: list[tuple[float, str]] = []
        last = 0
        delay = 0.0

        for match in marker.finditer(content):
            chunk = content[last:match.start()].strip()
            if chunk:
                parts.append((delay, chunk))
            delay = float(match.group(1))
            last = match.end()

        tail = content[last:].strip()
        if tail:
            parts.append((delay, tail))

        return parts or [(0.0, content.strip())]

    async def _send_single_reply(
        self,
        msg_type: str,
        sender_id: str,
        group_openid: str | None,
        content: str,
        msg_id: str | None,
    ) -> None:
        """Send one QQ message, supporting text and inline image syntax."""
        if not self._token:
            return

        image_pattern = re.compile(r'\[IMAGE:(https?://[^\]]+)\]')
        images = image_pattern.findall(content)
        text_content = image_pattern.sub('', content).strip()

        msg_id_used = False

        for i, img_url in enumerate(images):
            print(f"[QQBotPlugin] Sending image: {img_url[:50]}...")
            current_msg_id = msg_id if not msg_id_used else None
            caption = text_content if i == 0 and text_content else None

            if msg_type == "group" and group_openid:
                await send_group_image_message(self._token, group_openid, img_url, current_msg_id, caption)
            else:
                await send_c2c_image_message(self._token, sender_id, img_url, current_msg_id, caption)

            msg_id_used = True
            if i == 0:
                text_content = ""

        if not images and text_content:
            if msg_type == "group" and group_openid:
                await send_group_message(self._token, group_openid, text_content, msg_id)
            else:
                await send_c2c_message(self._token, sender_id, text_content, msg_id)

    async def _send_reply(self, msg_type: str, sender_id: str, group_openid: str | None, content: str, msg_id: str):
        """发送回复消息，支持图片和文字混发"""
        if not self._token:
            return

        try:
            parts = self._split_followups(content)
            first = True
            for delay, part in parts:
                if delay > 0:
                    await asyncio.sleep(delay)
                await self._send_single_reply(
                    msg_type=msg_type,
                    sender_id=sender_id,
                    group_openid=group_openid,
                    content=part,
                    msg_id=msg_id if first else None,
                )
                first = False

            print(f"[QQBotPlugin] Reply sent to {sender_id} (parts: {len(parts)})")
        except Exception as e:
            print(f"[QQBotPlugin] Failed to send reply: {e}")

    def stop(self) -> None:
        """停止并从 Gateway 注销"""
        super().stop()
        
        # 从 Gateway 注销
        if self.kernel:
            self.kernel.gateway.unregister_channel(self.channel_id)
        
        if self._ws and self._loop:
            asyncio.run_coroutine_threadsafe(self._ws.stop(), self._loop)
        if self._thread:
            self._thread.join(timeout=5)
        print("[QQBotPlugin] Stopped")
