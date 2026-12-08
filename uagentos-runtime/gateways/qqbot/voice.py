"""QQ Bot 语音处理模块 - 下载、转换、转录"""
import asyncio
import tempfile
import os
import httpx

# 懒加载，避免启动时加载大模型
_whisper_model = None


def _get_whisper_model():
    """懒加载 Whisper 模型"""
    global _whisper_model
    if _whisper_model is None:
        from faster_whisper import WhisperModel
        print("[Voice] 加载 Whisper 模型 (首次可能需要下载)...")
        _whisper_model = WhisperModel("base", device="auto", compute_type="auto")
        print("[Voice] Whisper 模型加载完成")
    return _whisper_model


async def download_voice(url: str, token: str | None = None) -> bytes:
    """下载语音文件"""
    headers = {}
    if token:
        headers["Authorization"] = f"QQBot {token}"

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url, headers=headers)
        if resp.status_code != 200:
            raise RuntimeError(f"下载语音失败: {resp.status_code}")
        return resp.content


def silk_to_wav(silk_data: bytes) -> bytes:
    """SILK 格式转 WAV"""
    import pilk

    with tempfile.NamedTemporaryFile(suffix='.silk', delete=False) as silk_file:
        silk_file.write(silk_data)
        silk_path = silk_file.name

    wav_path = silk_path.replace('.silk', '.wav')
    try:
        pilk.silk_to_wav(silk_path, wav_path)
        with open(wav_path, 'rb') as f:
            return f.read()
    finally:
        for p in [silk_path, wav_path]:
            if os.path.exists(p):
                os.remove(p)


def transcribe_audio(wav_data: bytes, language: str = "zh") -> str:
    """使用本地 Whisper 转录音频"""
    model = _get_whisper_model()

    with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as wav_file:
        wav_file.write(wav_data)
        wav_path = wav_file.name

    try:
        segments, info = model.transcribe(wav_path, language=language)
        text = "".join(segment.text for segment in segments)
        return text.strip()
    finally:
        if os.path.exists(wav_path):
            os.remove(wav_path)


async def process_voice_attachment(attachment: dict, token: str | None = None) -> str | None:
    """处理语音附件，返回转录文本

    Args:
        attachment: QQ 语音附件信息，包含 url, content_type, filename 等
        token: QQ Bot token，用于下载需要鉴权的文件

    Returns:
        转录文本，失败返回 None
    """
    url = attachment.get("url")
    if not url:
        print("[Voice] 附件缺少 URL")
        return None

    content_type = attachment.get("content_type", "")
    filename = attachment.get("filename", "voice.silk")

    print(f"[Voice] 处理语音: {filename} ({content_type})")

    try:
        # 1. 下载
        voice_data = await download_voice(url, token)
        print(f"[Voice] 下载完成: {len(voice_data)} bytes")

        # 2. 格式转换 (SILK -> WAV)
        if "silk" in content_type.lower() or filename.endswith('.silk'):
            loop = asyncio.get_event_loop()
            wav_data = await loop.run_in_executor(None, silk_to_wav, voice_data)
            print(f"[Voice] SILK 转 WAV: {len(wav_data)} bytes")
        else:
            # 假设已经是可识别格式
            wav_data = voice_data

        # 3. 转录
        loop = asyncio.get_event_loop()
        text = await loop.run_in_executor(None, transcribe_audio, wav_data)
        print(f"[Voice] 转录结果: {text[:50]}..." if len(text) > 50 else f"[Voice] 转录结果: {text}")

        return text

    except Exception as e:
        print(f"[Voice] 处理失败: {e}")
        return None
