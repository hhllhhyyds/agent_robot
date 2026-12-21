"""大脑配置：全部来自环境变量，带安全默认值。"""
from __future__ import annotations

import os
from dataclasses import dataclass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    v = os.environ.get(name)
    try:
        return int(v) if v not in (None, "") else default
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    v = os.environ.get(name)
    try:
        return float(v) if v not in (None, "") else default
    except ValueError:
        return default


@dataclass
class Settings:
    # HTTP 服务
    brain_host: str = "0.0.0.0"
    brain_port: int = 8765
    web_dir: str = os.path.join(ROOT, "web")
    db_path: str = os.path.join(ROOT, "data", "memory.sqlite3")

    # 商用大模型（OpenAI 兼容协议；默认指向 DeepSeek）
    llm_provider: str = "auto"  # auto | deepseek | mock
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-flash"
    vision_model: str = ""  # 留空则用 llm_model（deepseek-flash 支持图像输入）
    llm_timeout_s: float = 60.0
    llm_max_tokens: int = 2048  # 推理型模型会先消耗 reasoning tokens；给小了可能没有正文

    # 语音：browser（手机浏览器自带）| deepseek（服务端 ASR/TTS 接口）| auto
    # 默认 browser（免费）；只有显式设为 deepseek 才会调用官方 /v1/tools/*（按量计费）
    asr_provider: str = "browser"
    tts_provider: str = "browser"
    tts_voice: str = "stella"

    # 底盘（ESP32 或本地模拟器），TCP 行协议
    robot_host: str = "127.0.0.1"
    robot_port: int = 3333
    robot_autoconnect: bool = True

    # 运动安全限幅（大脑侧）
    max_linear: float = 0.25
    max_turn: float = 0.30
    max_duration_ms: int = 3000
    default_duration_ms: int = 800
    keepalive_ms: int = 150

    # 可选 TLS（手机浏览器在局域网使用摄像头/麦克风需要 https）
    tls_cert: str = ""
    tls_key: str = ""

    @property
    def effective_llm_provider(self) -> str:
        if self.llm_provider == "auto":
            return "deepseek" if self.llm_api_key else "mock"
        return self.llm_provider.strip().lower()

    @property
    def effective_asr_provider(self) -> str:
        if self.asr_provider == "auto":
            return "deepseek" if self.llm_api_key else "browser"
        return self.asr_provider.strip().lower()

    @property
    def effective_tts_provider(self) -> str:
        if self.tts_provider == "auto":
            return "deepseek" if self.llm_api_key else "browser"
        return self.tts_provider.strip().lower()

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            brain_host=os.environ.get("BRAIN_HOST", "0.0.0.0"),
            brain_port=_int("BRAIN_PORT", 8765),
            db_path=os.environ.get("BRAIN_DB", os.path.join(ROOT, "data", "memory.sqlite3")),
            llm_provider=os.environ.get("LLM_PROVIDER", "auto"),
            llm_api_key=os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("LLM_API_KEY") or "",
            llm_base_url=os.environ.get("LLM_BASE_URL") or os.environ.get("DEEPSEEK_BASE_URL") or "https://api.deepseek.com",
            llm_model=os.environ.get("LLM_MODEL", "deepseek-flash"),
            vision_model=os.environ.get("VISION_MODEL", ""),
            llm_timeout_s=_float("LLM_TIMEOUT_S", 60.0),
            llm_max_tokens=_int("LLM_MAX_TOKENS", 2048),
            asr_provider=os.environ.get("ASR_PROVIDER", "browser"),
            tts_provider=os.environ.get("TTS_PROVIDER", "browser"),
            tts_voice=os.environ.get("TTS_VOICE", "stella"),
            robot_host=os.environ.get("ESP32_HOST", "127.0.0.1"),
            robot_port=_int("ESP32_PORT", 3333),
            robot_autoconnect=_bool("ROBOT_AUTOCONNECT", True),
            max_linear=_float("MAX_LINEAR", 0.25),
            max_turn=_float("MAX_TURN", 0.30),
            max_duration_ms=_int("MAX_DURATION_MS", 3000),
            default_duration_ms=_int("DEFAULT_DURATION_MS", 800),
            keepalive_ms=_int("KEEPALIVE_MS", 150),
            tls_cert=os.environ.get("TLS_CERT", ""),
            tls_key=os.environ.get("TLS_KEY", ""),
        )
