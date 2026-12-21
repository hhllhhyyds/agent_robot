"""大模型适配层：商用大模型走 OpenAI 兼容协议；无 key 时用 mock 保证全链路可跑通。"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Dict, List


class LLMError(RuntimeError):
    """模型调用失败（网络、鉴权、额度、协议等）。"""


def _text_of(content: Any) -> str:
    """从 OpenAI 风格的 content（字符串或内容块数组）里抽取纯文本。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "\n".join(parts)
    return str(content or "")


class LLMProvider:
    name = "base"
    model = ""
    is_mock = False

    def chat(self, messages: List[Dict[str, Any]], model: str = "") -> str:
        raise NotImplementedError

    def describe(self, image_b64: str, prompt: str, view: str = "front") -> str:
        raise NotImplementedError


class MockLLM(LLMProvider):
    """不联网、零成本的模拟模型：只用于在拿到 API key 之前验证整条链路。

    它不会真正“看懂”图片，返回的是按视角区分的固定文本；所有输出都带
    “（模拟模式）”前缀，方便在界面和日志里一眼分辨。
    """

    name = "mock"
    model = "mock-vision+text"
    is_mock = True

    _SCENES = {
        "front": "正前方是一张桌子，桌面上放着几样东西。",
        "left": "左侧画面里有一盆绿植，叶子伸到桌边。",
        "right": "右侧画面里有一摞书，旁边放着一个杯子。",
        "back": "身后是房间的另一侧，能看到一把椅子和墙。",
    }

    def describe(self, image_b64: str, prompt: str, view: str = "front") -> str:
        scene = self._SCENES.get(view, "我看到了摄像头前的一片画面，但模拟模式无法真正识别内容。")
        return "（模拟视觉）" + scene

    def chat(self, messages: List[Dict[str, Any]], model: str = "") -> str:
        last_user = ""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                last_user = _text_of(msg.get("content", ""))
                break
        marker = "[当前画面描述]"
        if marker in last_user:
            desc = last_user.split(marker, 1)[1].strip()
            return "（模拟模式）根据我此刻看到的画面：" + desc
        short = last_user.strip().replace("\n", " ")
        if len(short) > 60:
            short = short[:60] + "…"
        if not short:
            return "（模拟模式）我在这儿。接入真实大模型后，我就能真正回答你。"
        return "（模拟模式）我听见了：「%s」。现在还没接入真实大模型，接入后我就能真正理解并回答你。" % short


class OpenAICompatibleLLM(LLMProvider):
    """调用商用大模型（默认 DeepSeek：base=https://api.deepseek.com, model=deepseek-flash）。

    也可指向任意 OpenAI 兼容服务：设置 LLM_BASE_URL / LLM_MODEL / LLM_API_KEY。
    """

    def __init__(self, api_key: str, base_url: str = "https://api.deepseek.com",
                 model: str = "deepseek-flash", vision_model: str = "", timeout_s: float = 60.0,
                 provider_name: str = "deepseek", max_tokens: int = 2048):
        if not api_key:
            raise LLMError("缺少 API key（请设置 DEEPSEEK_API_KEY 或 LLM_API_KEY）")
        self.name = provider_name
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.vision_model = vision_model or model
        self.timeout_s = timeout_s
        self.max_tokens = int(max_tokens)
        self.is_mock = False

    def _post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        url = self.base_url + path
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.api_key,
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:600]
            raise LLMError("模型接口返回 HTTP %s：%s" % (exc.code, body))
        except Exception as exc:  # 网络超时、DNS 等
            raise LLMError("模型接口调用失败：%s" % exc)
        try:
            return json.loads(raw)
        except ValueError:
            raise LLMError("模型接口返回了非 JSON 内容：%s" % raw[:300])

    def chat(self, messages: List[Dict[str, Any]], model: str = "") -> str:
        payload = {
            "model": model or self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "temperature": 0.7,
            "stream": False,
        }
        data = self._post("/chat/completions", payload)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise LLMError("模型返回结构不符合预期：%s" % json.dumps(data, ensure_ascii=False)[:300])
        text = (content or "").strip()
        if not text:
            usage = data.get("usage") or {}
            raise LLMError("模型没有返回正文（finish_reason=%s，usage=%s）。推理型模型可能把 max_tokens 用在了思考上，"
                           "请调大 LLM_MAX_TOKENS 后重试。" % (data["choices"][0].get("finish_reason"), usage))
        return text

    def describe(self, image_b64: str, prompt: str, view: str = "front") -> str:
        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image_b64, "detail": "low"}},
        ]
        messages = [
            {"role": "system", "content": "你是一个机器人的视觉感知模块。只描述你真实看到的内容，简洁、客观、中文，不超过三句话。"},
            {"role": "user", "content": content},
        ]
        return self.chat(messages, model=self.vision_model)


def build_llm(settings) -> LLMProvider:
    provider = settings.effective_llm_provider
    if provider == "mock":
        return MockLLM()
    if provider in ("deepseek", "openai", "openai-compatible", "openai_compatible"):
        return OpenAICompatibleLLM(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            vision_model=settings.vision_model,
            timeout_s=settings.llm_timeout_s,
            provider_name=provider,
            max_tokens=settings.llm_max_tokens,
        )
    raise LLMError("未知的 LLM_PROVIDER：%s（可选 auto / deepseek / mock）" % provider)
