"""Microsoft Copilot 自研直连引擎（纯 Python 标准库，零第三方依赖，不依赖任何浏览器 / Edge）。

工作方式（全部在本项目内自研实现）：
  1. 登录：OAuth 2.0 设备码流程（微软公共客户端，无需浏览器窗口、不读写 Edge 任何数据）。
     在设置中心『AI 接口 → Microsoft Copilot』里点『登录此微软帐号』，AmikaNG 向微软申请一个验证码，
     你在手机或任意电脑上打开验证码页登录一次；AmikaNG 后台轮询令牌端点，拿到
     access_token / refresh_token 后保存在私有文件 data/copilot/token.json。
     令牌快到期时用 refresh_token 走纯 HTTP 自动续期，不需要再次登录。
  2. 对话：直连 Copilot 官方聊天通道（SignalR JSON hub WebSocket）
     wss://substrate.office.com/m365Copilot/Chathub/<oid>@<tenant>，
     发送标准 chat 调用帧，按记录分隔符 \\x1e 解析 update / writeAtCursor 增量文本，
     流式返回给网关、对话、翻译、会议纪要等所有模块。
  3. 不启动任何浏览器窗口 / 后台进程；退出登录只删除本地令牌文件。

协议常量与帧格式参考公开逆向资料（Windows-Copilot-API，MIT 许可）并在本项目内独立实现。
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Iterator, Optional

from .base import BackendError, BackendUnavailable, ChatResult, StreamChunk
from .. import netguard

log = logging.getLogger("amika_ng.copilot")

PROVIDER_NAME = "copilot"
COPILOT_TYPES = ("copilot", "edge_copilot", "ms_copilot", "microsoft_copilot")
DEFAULT_URL = "https://copilot.com/"
TOKEN_REL = "data/copilot/token.json"
DEVICE_REL = "data/copilot/device_login.json"
BROWSER_REL = "data/copilot/browser_login.json"
LEGACY_STATE_REL = "data/copilot/edge.json"
LEGACY_PROFILE_REL = "data/copilot_edge"

# ------------------------------------------------------------------ OAuth 设备码（微软公共客户端）
OAUTH_TENANT = "consumers"
AUTHORITY = f"https://login.microsoftonline.com/{OAUTH_TENANT}/oauth2/v2.0"
DEVICECODE_URL = f"{AUTHORITY}/devicecode"
TOKEN_URL = f"{AUTHORITY}/token"
# 微软公共客户端（设备码流程可用；scopes 指向 Copilot 的 substrate 资源）
CLIENT_ID = "d3590ed6-52b3-4102-aeff-aad2292ab01c"
# copilot.com 网页真正使用的 broker 客户端（SPA + PKCE）：用它换到的令牌才能连上
# substrate.office.com 的 Copilot 聊天通道；设备码客户端换来的令牌会被通道 403。
BROKER_CLIENT_ID = "4765445b-32c6-49b0-83e6-1d93765276ca"
BROKER_REDIRECT_URI = "https://copilot.com/spalanding"
BROKER_AUTHORITY = "https://login.microsoftonline.com/9188040d-6c67-4c5b-b112-36a304b66dad"
TOKEN_ORIGIN = "https://copilot.com"
CHAT_SCOPE = "https://substrate.office.com/sydney/v2/.default openid profile offline_access"
TOKEN_REFRESH_MARGIN = 300.0

# ------------------------------------------------------------------ SignalR 聊天通道
CHATHUB_URL = "wss://substrate.office.com/m365Copilot/Chathub/{oid}@{tenant}"
MSA_TENANT = "84df9e7f-e9f6-40af-b435-aaaaaaaaaaaa"
RECORD_SEPARATOR = "\x1e"
HUB_PARAMS = {
    "source": '"officeweb"',
    "product": "Office",
    "agentHost": "Bizchat.FullScreen",
    "licenseType": "Free",
    "isEdu": "false",
    "agent": "web",
    "scenario": "OfficeWebFreeConsumerCopilot",
}
VARIANTS = (
    "EnableMcpServerWidgets,feature.EnableMcpServerWidgets,feature.EnableImageGenSystemCapacityThrottled,"
    "feature.EnableLuForChatCIQ,feature.enableChatCIQPlugin,EnableRequestPlugins,feature.EnableSensitivityLabels,"
    "feature.EnableCloudflareTurnstileValidation,EnableUnsupportedUrlDetector,feature.IsCustomEngineCopilotEnabled,"
    "feature.bizchatfluxv3,feature.enablechatpages,feature.enableCodeCanvas,feature.turnOnWorkTabRecommendation,"
    "feature.turnOnDARecommendation,feature.IsStreamingModeInChatRequestEnabled,IncludeSourceAttributionsConcise,"
    "SkipPublishEmptyMessage,feature.EnableDeduplicatingSourceAttributions,feature.IsCitationsReferencesOutputEnabled,"
    "feature.enableDeltaStreamingForReferences,feature.enableIncludeReferencesInDeltaResponse,"
    "feature.enablereferencesforagents,feature.EnableCodeInterpreterConversion,cdxcipreviewmsg,"
    "Enable3PActionProgressMessages,feature.enableClientWebRtc,feature.cwcfluxv3fe,feature.cwcfluxv3fem,"
    "feature.EnableReferencesListCompleteSignal,feature.analyst_agent_parity,feature.StorageMessageSplitDisabled,"
    "SingletonEnvOn,cdxenablefccinmainline,cdxenablefccinresearcher,EnableComposeWidget,"
    "feature.EnableResearcherTodoListObserver,feature.EnableResearcherTodoObserverSlim,feature.EnableResearchSteering,"
    "feature.EnableResearcherTodoSummarizerPacing,agt_researcheragent_enableMemoryRead,"
    "cdxweb_search_citations_answer_cards,agt_bizchat_enableEmailListSdlCard,agt_bizchat_enableEmailHeroSdlCard,"
    "cdxnews_sdl_card,agt_bizchat_enableImageListSdlCard,agt_webagent_enableImageListSdlCard,cdximage_sdl_card,"
    "agt_bizchat_enableMeetingListSdlCard,agt_bizchat_enableMeetingHeroSdlCard,cdxshopping_berry_answer_card_msa,"
    "enable_sdl_widgets,feature.EnableShoppingCashback,agt_module_enableModelDrivenUX,"
    "agt_webagent_enableGenUIHtmlRendering,agt_module_skipGenuiRunIfNoToolWidgets,"
    "unitab_msa_enableEducationLearningTool,skds_msa_EnableGlobalIndex,feature.EnableConversationActions,"
    "feature.cwcallowedos,feature.EnableMergingPureDeltas,feature.disabledisallowedmsgs,"
    "feature.enableCitationsForSynthesisData,feature.EnableConversationShareApis,"
    "feature.EnableConversationShareApisForMsa,feature.EnableAmsArtifactsInShare,"
    "feature.EnableShareTypeLookupOnRedeem,feature.EnableShareTokenIdInContentApi,feature.EnableGoodbyeDrainGate,"
    "feature.enableGenerateGraphicArtOptionsSet,cdximagen,feature.EnableUpdatedUXForConfirmationDialog,"
    "cdxenablerenderforisocomp,feature.EnableDesignEditorImageGrounding,feature.EnableDesignerEditor,"
    "feature.EnableSkipRehydrationForSpeCIdImages,feature.sourcescontrolmainline,feature.sourcescontrolmainlineal,"
    "rich_responses,feature.EnableBase64DataInMessageAnnotations,feature.EnableSkipEmittingMessageOnFlush,"
    "feature.EnableRemoveEmptySourceAttributions,feature.EnableRemoveStreamingMode"
)
OPTIONS_SETS = [
    "update_textdoc_response_after_streaming", "enable_search_result_progress_messages", "cwc_flux_image",
    "cwc_code_interpreter", "cwc_code_interpreter_amsfix", "enable_msa_user", "cwcgptv", "gptvnorm2048",
    "pdnascan", "cwc_code_interpreter_citation_fix", "code_interpreter_interactive_charts",
    "code_interpreter_matplotlib_patching", "cwc_fileupload_odb", "update_memory_plugin",
    "add_custom_instructions", "cwc_flux_v3", "flux_v3_progress_messages", "enable_batch_token_processing",
    "enable_gg_gpt", "enable_inferred_memory_read", "cwc_table_context", "flux_v3_references",
    "flux_v3_references_entities", "flux_v3_references_ci", "add_filestore_filetype",
    "flux_v3_image_gen_enable_story", "rich_responses", "web_search_citations_answer_cards",
]
ALLOWED_MESSAGE_TYPES = [
    "Chat", "Suggestion", "InternalSearchQuery", "Disengaged", "InternalLoaderMessage", "Progress",
    "GeneratedCode", "RenderCardRequest", "AdsQuery", "SemanticSerp", "GenerateContentQuery",
    "GenerateGraphicArt", "SearchQuery", "ConfirmationCard", "AuthError", "DeveloperLogs", "TriggerPlugin",
    "HintInvocation", "MemoryUpdate", "EndOfRequest", "TriggerConfirmation", "ResumeInvokeAction",
    "ResumeUserInputRequest", "TriggerUserInputRequest", "EscapeHatch", "TriggerPluginAuth",
    "ResumePluginAuth", "SideBySide", "ReferencesListComplete", "SwitchRespondingEndpoint",
]
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0")

# --------------------------------------------------- 付费消费者通道（M365 Premium 权益）
# 实测（copilot.cloud.microsoft 抓包）：付费消费者走的是
#   scenario=OfficeWebPremiumConsumerCopilot & licenseType=Premium
# 而不是 earlier 猜测的 OfficeWebPaidCopilot（那个值服务端直接 403）。
SCENARIO_PREMIUM_CONSUMER = "OfficeWebPremiumConsumerCopilot"
LICENSE_PREMIUM_CONSUMER = "Premium"

PREMIUM_OPTIONS_SETS = [
    "search_result_progress_messages_with_search_queries", "update_textdoc_response_after_streaming",
    "deepleo_networking_timeout_10minutes_canmore", "enable_search_result_progress_messages",
    "cwc_flux_image", "cwc_code_interpreter", "cwc_code_interpreter_amsfix", "enable_msa_user", "cwcgptv",
    "flux_v3_gptv_enable_upload_multi_image_in_turn_wo_ch", "gptvnorm2048", "pdnascan",
    "cwc_code_interpreter_citation_fix", "code_interpreter_interactive_charts",
    "cwc_code_interpreter_interactive_charts_inline_image", "code_interpreter_matplotlib_patching",
    "cwc_fileupload_odb", "update_memory_plugin", "add_custom_instructions", "cwc_flux_v3",
    "flux_v3_progress_messages", "enable_batch_token_processing", "enable_gg_gpt",
    "enable_inferred_memory_read", "flux_v3_references", "flux_v3_references_entities",
    "flux_v3_references_ci", "add_filestore_filetype", "cwc_code_interpreter_citation_sourceannotations",
    "cdxcwc_code_interpreter_hallucinated_url_filter", "flux_v3_image_gen_enable_non_watermarked_storage",
    "flux_v3_image_gen_enable_story", "rich_responses",
    "enable_strongly_typed_bing_grounding_conversion", "web_search_citations_answer_cards",
    "writingblocks_email_provider", "pages_citations", "pages_citations_multiturn",
]
PREMIUM_ALLOWED_MESSAGE_TYPES = [
    "Chat", "BillingInfo", "Suggestion", "InternalSearchQuery", "Disengaged", "InternalLoaderMessage",
    "Progress", "GeneratedCode", "RenderCardRequest", "AdsQuery", "SemanticSerp", "GenerateContentQuery",
    "GenerateGraphicArt", "SearchQuery", "ConfirmationCard", "AuthError", "DeveloperLogs", "TriggerPlugin",
    "HintInvocation", "MemoryUpdate", "EndOfRequest", "TriggerConfirmation", "ResumeInvokeAction",
    "ResumeUserInputRequest", "TriggerUserInputRequest", "EscapeHatch", "TriggerPluginAuth",
    "ResumePluginAuth", "SideBySide", "ReferencesListComplete", "CompleteExtension", "TriggerExtension",
    "SwitchRespondingEndpoint", "PromotedCapabilities", "NetworkInfo", "AdBlock",
]
PREMIUM_GPTS = [{
    "id": "cwc-as-gpt-scenario",
    "source": "BuiltInAgents",
    "clientOverrides": {
        "capabilities": [{"name": "WebSearch"}, {"name": "WorkSearch"}],
        "deepResearchModels@odata.type": "Collection(String)",
    },
}]
AD_PREFERENCES = {
    "requestAds": True,
    "adCount": 2,
    "supportedAdTypes": ["text", "product"],
    "supportedBehaviors": ["expanded", "noAdVoice"],
    "supportedAdExtensions": ["logo", "productRating", "badge", "callout", "freeShipping",
                              "localInventory", "strikethroughPrice", "priceHighlight", "officialSite",
                              "image", "siteLink", "promotion"],
}

STATE_LABELS = {
    "ready": "已登录，可直连对话（无浏览器 / 无窗口）",
    "need_login": "未登录：请在设置中心『AI 接口』的 Microsoft Copilot 区域填微软帐号并点『登录此微软帐号』",
    "signing_in": "等待完成微软帐号登录（设备码）",
    "loading": "正在连接 Microsoft Copilot…",
    "not_started": "尚未登录（首次使用需在设置中心登录一次）",
}

# ====================================================================== 模型目录（与 Office Copilot 模型选择器对齐）
# Copilot 聊天通道里，模型不是用单独的 model 字段选的，而是由 chat 帧的 `tone` 字段
# 与 WebSocket 查询串的 `scenario` / `licenseType` 共同决定：
#   - tone 指定模型家族/档位（如 Claude_Sonnet、Claude_Opus、Claude_Fable、
#     Gpt_62_Sol_Reasoning、Gpt_61_Sol_Reasoning）；
#   - scenario + licenseType 决定同一 tone 实际落到哪个模型、是否放行：
#       OfficeWebFreeConsumerCopilot / Free    当前 copilot.com 免费消费者版默认（自动）
#       OfficeWebIncludedCopilot / Starter     随订阅包含的场景（Claude Fable 5、GPT-6.1 Sol）
#       OfficeWebPaidCopilot / Premium          付费场景（Claude Sonnet 5.5、Claude Opus 5.5、GPT-6.2 Sol）
#   - Claude Fable 5 额外接受 `thinkingLevel`（low/medium/high/xhigh/max，默认 high）。
# 模型是否可用最终取决于登录的微软帐号实际拥有的 Copilot 权益（无权益时微软会拒绝并返回错误）。
AUTO_MODEL = "auto"
SCENARIO_FREE = "OfficeWebFreeConsumerCopilot"
LICENSE_FREE = "Free"
# 实测：带 Copilot 权益的消费者订阅（Microsoft 365 Premium）统一走 Premium 消费者场景，
# Claude / GPT 各档都在同一场景下按 tone 选择，不再区分 Paid / Included 两个旧场景。
SCENARIO_INCLUDED = SCENARIO_PREMIUM_CONSUMER
LICENSE_INCLUDED = LICENSE_PREMIUM_CONSUMER
SCENARIO_PAID = SCENARIO_PREMIUM_CONSUMER
LICENSE_PAID = LICENSE_PREMIUM_CONSUMER

COPILOT_MODELS: list[dict] = [
    {
        "id": AUTO_MODEL, "label": "自动", "display": "自动（Auto）", "vendor": "Microsoft", "group": "自动",
        "desc": "任务的最佳模型：由 Copilot 根据当前任务自动挑选最合适的模型",
        "tone": "Magic", "scenario": None, "license_type": None, "credits": False,
        "aliases": ["auto", "automatic", "copilot", "m365-copilot", "magic", "默认", "自动"],
    },
    {
        "id": "claude-sonnet-5.5", "label": "Claude Sonnet 5.5", "display": "Claude Sonnet 5.5",
        "vendor": "Anthropic", "group": "Claude",
        "desc": "Anthropic Claude Sonnet 5.5 · 通用对话 / 写作 / 分析（需 Copilot 付费权益）",
        "tone": "Claude_Sonnet_Reasoning", "scenario": SCENARIO_PAID, "license_type": LICENSE_PAID, "credits": False,
        "aliases": ["claude", "claude-sonnet", "claude-sonnet-5.5", "claude-sonnet-5-5", "claude-sonnet-55",
                    "sonnet", "sonnet-5.5", "sonnet-5-5", "sonnet5.5", "sonnet 5.5"],
    },
    {
        "id": "claude-opus-5.5", "label": "Claude Opus 5.5", "display": "Claude Opus 5.5",
        "vendor": "Anthropic", "group": "Claude",
        "desc": "Anthropic Claude Opus 5.5 · 高阶推理（需 Copilot 付费权益，受优先访问额度限制）",
        "tone": "Claude_Opus", "scenario": SCENARIO_PAID, "license_type": LICENSE_PAID, "credits": False,
        "aliases": ["claude-opus", "claude-opus-5.5", "claude-opus-5-5", "claude-opus-55",
                    "opus", "opus-5.5", "opus-5-5", "opus5.5", "opus 5.5"],
    },
    {
        "id": "claude-fable-5", "label": "Claude Fable 5", "display": "Claude Fable 5",
        "vendor": "Anthropic", "group": "Claude",
        "desc": "Anthropic Claude Fable 5 · 深度创作与推理（使用 Copilot 点数；思考强度 low…max，默认 high）",
        "tone": "Claude_Fable", "scenario": SCENARIO_INCLUDED, "license_type": LICENSE_INCLUDED,
        "credits": True, "thinking_levels": ["low", "medium", "high", "xhigh", "max"], "default_thinking": "high",
        "aliases": ["claude-fable", "claude-fable-5", "claude-fable-5.1", "claude-fable-5-1", "claude-fable-51",
                    "fable", "fable-5", "fable-5.1", "fable 5", "claude fable 5"],
    },
    {
        "id": "gpt-6.2-sol", "label": "GPT-6.2 Sol", "display": "GPT-6.2 Sol",
        "vendor": "OpenAI", "group": "GPT",
        "desc": "OpenAI GPT-6.2 Sol · 深度推理",
        "tone": "Gpt_62_Sol_Reasoning", "scenario": SCENARIO_PAID, "license_type": LICENSE_PAID, "credits": False,
        "aliases": ["gpt-6.2-sol", "gpt-6-2-sol", "gpt62-sol", "gpt62sol", "gpt-6.2 sol", "gpt 6.2 sol", "gpt62"],
    },
    {
        "id": "gpt-6.1-sol", "label": "GPT-6.1 Sol", "display": "GPT-6.1 Sol",
        "vendor": "OpenAI", "group": "GPT",
        "desc": "OpenAI GPT-6.1 Sol · 深度推理（需 Copilot 高级权益；受每日、每周额度限制）",
        "tone": "Gpt_61_Sol_Reasoning", "scenario": SCENARIO_INCLUDED, "license_type": LICENSE_INCLUDED, "credits": False,
        "aliases": ["gpt-6.1-sol", "gpt-6-1-sol", "gpt61-sol", "gpt61sol", "gpt-6.1 sol", "gpt 6.1 sol", "gpt61"],
    },
]
_MODEL_BY_ID: dict[str, dict] = {m["id"]: m for m in COPILOT_MODELS}
_MODEL_ALIASES: dict[str, str] = {}
for _m in COPILOT_MODELS:
    for _a in [_m["id"], _m["label"], _m["display"], *_m.get("aliases", [])]:
        _MODEL_ALIASES.setdefault(str(_a).strip().lower(), _m["id"])


def normalize_model_id(value: object) -> str:
    """把配置 / 界面 / 命令行的模型写法归一成目录 id；未知写法回退到 'auto'。"""
    raw = str(value or "").strip()
    if not raw:
        return AUTO_MODEL
    low = raw.lower().replace("–", "-").replace("—", "-")
    low_compact = " ".join(low.split())
    if low_compact in _MODEL_ALIASES:
        return _MODEL_ALIASES[low_compact]
    dashed = low_compact.replace("_", "-").replace(" ", "-")
    dashed = re.sub(r"-{2,}", "-", dashed)
    if dashed in _MODEL_ALIASES:
        return _MODEL_ALIASES[dashed]
    # 容错：按关键字识别（如 "claude-opus-5.5[1m]" / "claude sonnet 5.5"）
    if "fable" in dashed:
        return "claude-fable-5"
    if "opus" in dashed:
        return "claude-opus-5.5"
    if "sonnet" in dashed:
        return "claude-sonnet-5.5"
    if "gpt" in dashed and "6.2" in dashed and "sol" in dashed:
        return "gpt-6.2-sol"
    if "gpt" in dashed and "6.1" in dashed and "sol" in dashed:
        return "gpt-6.1-sol"
    return AUTO_MODEL


def model_info(model: object = None) -> dict:
    """返回模型目录条目（未知写法按 auto 处理）。"""
    return dict(_MODEL_BY_ID[normalize_model_id(model)])


def copilot_model_list() -> list[dict]:
    """给设置界面 / CLI / API 用的模型清单（按选择器顺序：自动 → Claude → GPT）。"""
    rows: list[dict] = []
    for m in COPILOT_MODELS:
        rows.append({
            "id": m["id"], "label": m["label"], "display": m["display"], "vendor": m["vendor"],
            "group": m["group"], "desc": m["desc"], "tone": m["tone"],
            "scenario": m["scenario"] or HUB_PARAMS["scenario"],
            "license_type": m["license_type"] or HUB_PARAMS["licenseType"],
            "credits": bool(m.get("credits")),
            "thinking_levels": list(m.get("thinking_levels") or []),
            "default_thinking": m.get("default_thinking") or "",
        })
    return rows


def resolve_model_routing(model: object = None, *, scenario: Optional[str] = None,
                          license_type: Optional[str] = None,
                          thinking_level: Optional[str] = None) -> dict:
    """把所选模型解析成聊天通道需要的 (tone, scenario, licenseType, thinkingLevel)。

    ``scenario`` / ``license_type`` / ``thinking_level`` 非空时作为高级覆盖项；
    否则按模型目录取该模型的默认路由（auto 保持现有免费消费者版默认参数不变）。
    """
    info = model_info(model)
    tone = info["tone"]
    sc = str(scenario or "").strip() or info.get("scenario") or str(HUB_PARAMS["scenario"])
    lic = str(license_type or "").strip() or info.get("license_type") or str(HUB_PARAMS["licenseType"])
    level = ""
    levels = list(info.get("thinking_levels") or [])
    if levels:
        asked = str(thinking_level or "").strip().lower()
        level = asked if asked in levels else str(info.get("default_thinking") or "")
    return {
        "id": info["id"], "label": info["label"], "vendor": info["vendor"],
        "tone": tone, "scenario": sc, "license_type": lic,
        "thinking_level": level, "credits": bool(info.get("credits")),
    }


class CopilotAuthRequired(BackendUnavailable):
    """还没有有效的 Copilot 登录令牌（或刷新令牌也已失效），需要重新走设备码登录。"""


class _AuthExpired(Exception):
    """内部使用：聊天通道拒绝了 access_token，需要强制刷新后重试。"""


# ====================================================================== 通用工具
def _default_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _find_copilot_cfg(cfg: Optional[dict]) -> dict:
    if not isinstance(cfg, dict):
        return {}
    for item in cfg.get("providers") or []:
        if isinstance(item, dict) and (item.get("name") == PROVIDER_NAME
                                       or str(item.get("type") or "").lower() in COPILOT_TYPES):
            return dict(item)
    if cfg.get("name") == PROVIDER_NAME or str(cfg.get("type") or "").lower() in COPILOT_TYPES:
        return dict(cfg)
    return {}


def _resolve_ctx(root: Optional[str | os.PathLike], cfg: Optional[dict]) -> tuple[Path, dict]:
    if root is not None:
        root_p = Path(root)
    elif isinstance(cfg, dict) and cfg.get("_config_path"):
        root_p = Path(str(cfg["_config_path"])).resolve().parent
    else:
        root_p = _default_root()
    return root_p, _find_copilot_cfg(cfg)


def _token_path(root: Path) -> Path:
    return root / TOKEN_REL


def _device_path(root: Path) -> Path:
    return root / DEVICE_REL


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.replace(tmp, path)
    except OSError:
        try:
            path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass


def _ssl_context() -> ssl.SSLContext:
    """自研 TLS 上下文：禁用会话票据（部分网络环境对带 ticket 扩展的 TLS 握手会重置连接，
    实测加上 OP_NO_TICKET 后连接微软登录 / substrate 端点稳定成功）。"""
    ctx = ssl.create_default_context()
    try:
        ctx.options |= ssl.OP_NO_TICKET
    except Exception:  # noqa: BLE001
        pass
    return ctx


def _http_post_form(url: str, data: dict, *, timeout: float = 30.0,
                    headers: Optional[dict] = None, retries: int = 3) -> tuple[int, dict]:
    body = urllib.parse.urlencode(data).encode("utf-8")
    hdrs = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
        "User-Agent": _UA,
    }
    # Origin 头必须按客户端类型区分：
    #  * 设备码用的公用客户端（非 SPA）一旦收到 Origin，微软会判定为“跨域换令牌”，返回
    #    AADSTS90023: Cross-origin token redemption is permitted only for the
    #    'Single-Page Application' client-type；
    #  * copilot.com 网页实际使用的 broker 客户端（SPA）反过来强制要求 Origin，
    #    否则报 invalid_request: Proof Key for Code Exchange is required ...。
    if str(data.get("client_id") or "") == BROKER_CLIENT_ID:
        hdrs["Origin"] = TOKEN_ORIGIN
    elif "/oauth2/v2.0/token" not in url:
        hdrs["Origin"] = "https://copilot.com"
    if headers:
        hdrs.update(headers)
    last_err: dict = {}
    for attempt in range(max(1, int(retries))):
        req = urllib.request.Request(url, data=body, headers=hdrs, method="POST")
        try:
            opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_ssl_context()))
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                try:
                    return int(resp.status), json.loads(raw)
                except ValueError:
                    return int(resp.status), {"raw": raw}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                return int(exc.code), json.loads(raw)
            except ValueError:
                return int(exc.code), {"raw": raw}
        except Exception as exc:  # noqa: BLE001 - 网络异常统一转成 (0, 错误信息)，可重试
            last_err = {"error": type(exc).__name__, "error_description": str(exc)}
            if attempt + 1 < max(1, int(retries)):
                time.sleep(0.5 + 0.5 * attempt)
                continue
    return 0, last_err


def _jwt_payload(token: Optional[str]) -> dict:
    try:
        seg = str(token or "").split(".")[1]
        seg += "=" * (-len(seg) % 4)
        obj = json.loads(base64.urlsafe_b64decode(seg.encode("ascii")).decode("utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def parse_token_response(body: dict, fallback_account: str = "") -> Optional[dict]:
    """把 OAuth 令牌端点的响应解析成内部令牌结构（access_token / refresh_token / oid / account）。"""
    access = body.get("access_token")
    if not access:
        return None
    claims: dict = {}
    for src in (body.get("id_token"), access):
        for k, v in _jwt_payload(src).items():
            if v not in (None, ""):
                claims[k] = v
    ci: dict = {}
    if body.get("client_info"):
        try:
            seg = str(body["client_info"])
            seg += "=" * (-len(seg) % 4)
            ci = json.loads(base64.urlsafe_b64decode(seg.encode("ascii")).decode("utf-8"))
            if not isinstance(ci, dict):
                ci = {}
        except Exception:  # noqa: BLE001
            ci = {}
    oid = str(claims.get("oid") or ci.get("uid") or "")
    account = str(claims.get("preferred_username") or claims.get("upn") or claims.get("email")
                  or claims.get("unique_name") or fallback_account or "")
    now = time.time()
    return {
        "access_token": access,
        "refresh_token": body.get("refresh_token") or "",
        "oid": oid,
        "account": account,
        "scope": body.get("scope") or CHAT_SCOPE,
        "expires_at": now + int(body.get("expires_in") or 3600),
        "saved_at": now,
    }


# ====================================================================== 令牌存取 / 刷新
def load_token(root: Optional[str | os.PathLike] = None) -> dict:
    return _read_json(_token_path(Path(root) if root is not None else _default_root()))


def save_token(root: Optional[str | os.PathLike], token: dict) -> dict:
    _write_json(_token_path(Path(root) if root is not None else _default_root()), token)
    return token


def _token_valid(token: dict, now: Optional[float] = None) -> bool:
    now = time.time() if now is None else now
    return bool(token.get("access_token") and token.get("oid")
                and now < float(token.get("expires_at") or 0) - TOKEN_REFRESH_MARGIN)


def refresh_access_token(root: Optional[str | os.PathLike], token: dict) -> Optional[dict]:
    """用 refresh_token 走纯 HTTP 换新的 access_token；失败返回 None。"""
    if not token.get("refresh_token"):
        return None
    root_p = Path(root) if root is not None else _default_root()
    status, body = _http_post_form(TOKEN_URL, {
        "client_id": token.get("client_id") or CLIENT_ID,
        "grant_type": "refresh_token",
        "refresh_token": token["refresh_token"],
        "scope": CHAT_SCOPE,
        "client_info": "1",
    })
    if status != 200 or not body.get("access_token"):
        log.info("刷新 Copilot 令牌失败：HTTP %s %s", status, body.get("error") or "")
        return None
    renewed = parse_token_response(body, token.get("account") or "")
    if not renewed:
        return None
    renewed["refresh_token"] = renewed.get("refresh_token") or token["refresh_token"]
    renewed["oid"] = renewed.get("oid") or token.get("oid") or ""
    renewed["account"] = renewed.get("account") or token.get("account") or ""
    renewed["client_id"] = token.get("client_id") or CLIENT_ID
    save_token(root_p, renewed)
    return renewed


def ensure_access_token(root: Optional[str | os.PathLike], cfg: Optional[dict] = None, *,
                        force: bool = False) -> dict:
    """返回可用的令牌；过期则自动用 refresh_token 续期；无法续期时抛 CopilotAuthRequired。"""
    root_p, _pcfg = _resolve_ctx(root, cfg)
    token = load_token(root_p)
    if _token_valid(token) and not force:
        return token
    if token.get("refresh_token"):
        renewed = refresh_access_token(root_p, token)
        if renewed and renewed.get("access_token") and renewed.get("oid"):
            return renewed
    if _token_valid(token) and not force:
        return token
    raise CopilotAuthRequired(
        "Microsoft Copilot 尚未登录或登录已过期：请在 AmikaNG 设置中心 →『AI 接口』→ Microsoft Copilot 区域"
        "填写微软帐号并点『登录此微软帐号』（设备码登录，无需浏览器窗口），"
        "或运行：python -m amika_ng copilot login")


# ====================================================================== 设备码登录
def device_login_status(root: Optional[str | os.PathLike] = None) -> dict:
    root_p = Path(root) if root is not None else _default_root()
    pending = _read_json(_device_path(root_p))
    if not pending or time.time() > float(pending.get("expires_at") or 0):
        return {"pending": False}
    return {"pending": True, **pending}


def start_device_login(root: Optional[str | os.PathLike] = None, cfg: Optional[dict] = None, *,
                       account: str = "", client_id: Optional[str] = None) -> dict:
    """向微软申请一个设备码（给用户在手机/任意浏览器上完成登录），成功后立即返回验证码。"""
    root_p, pcfg = _resolve_ctx(root, cfg)
    acct = str(account or pcfg.get("account") or "").strip()
    cid = client_id or str(pcfg.get("oauth_client_id") or CLIENT_ID)
    status, body = _http_post_form(DEVICECODE_URL, {"client_id": cid, "scope": CHAT_SCOPE})
    if status != 200 or not body.get("device_code"):
        err = body.get("error_description") or body.get("error") or f"HTTP {status}"
        return {"ok": False, "state": "error", "error": f"向微软申请登录验证码失败：{err}"}
    now = time.time()
    pending = {
        "device_code": body["device_code"],
        "user_code": body.get("user_code") or "",
        "verification_uri": body.get("verification_uri") or "https://www.microsoft.com/link",
        "message": body.get("message") or "",
        "client_id": cid,
        "account": acct,
        "interval": int(body.get("interval") or 5),
        "started_at": now,
        "expires_at": now + int(body.get("expires_in") or 900),
    }
    _write_json(_device_path(root_p), pending)
    interval_min = max(1, int(pending["interval"] * 1.2 + 0.5))
    return {
        "ok": True, "state": "signing_in",
        "state_label": f"等待完成微软帐号登录（验证码 {pending['user_code']}）",
        "user_code": pending["user_code"], "verification_uri": pending["verification_uri"],
        "message": pending["message"], "expires_in": int(body.get("expires_in") or 900),
        "interval": interval_min, "account": acct,
        "instructions": (f"请打开 {pending['verification_uri']} ，输入验证码 {pending['user_code']}，"
                         f"并用你的微软帐号登录；完成后 AmikaNG 会自动保存登录态。"),
    }


def poll_device_login(root: Optional[str | os.PathLike] = None, cfg: Optional[dict] = None) -> dict:
    """查询一次设备码登录结果：signing_in（等待中）/ ready（已完成并保存令牌）/ expired / error。"""
    root_p, _pcfg = _resolve_ctx(root, cfg)
    pending = _read_json(_device_path(root_p))
    if not pending or not pending.get("device_code"):
        return {"ok": True, "state": "no_pending", "state_label": ""}
    if time.time() > float(pending.get("expires_at") or 0):
        try:
            _device_path(root_p).unlink()
        except OSError:
            pass
        return {"ok": False, "state": "expired", "error": "登录验证码已过期，请重新点『登录此微软帐号』获取新验证码"}
    status, body = _http_post_form(TOKEN_URL, {
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        "client_id": pending.get("client_id") or CLIENT_ID,
        "device_code": pending["device_code"],
        "client_info": "1",
    })
    if status == 200 and body.get("access_token"):
        token = parse_token_response(body, pending.get("account") or "")
        if not token or not token.get("oid"):
            return {"ok": False, "state": "error",
                    "error": "微软已返回令牌，但无法解析帐号标识（oid）；请确认登录的是个人微软帐号"}
        token["client_id"] = pending.get("client_id") or CLIENT_ID
        token["account"] = token.get("account") or pending.get("account") or ""
        save_token(root_p, token)
        try:
            _device_path(root_p).unlink()
        except OSError:
            pass
        return {"ok": True, "state": "ready", "state_label": STATE_LABELS["ready"],
                "account": token["account"], "token_expires_at": token.get("expires_at")}
    err = str(body.get("error") or "")
    if err in ("authorization_pending", "slow_down"):
        if err == "slow_down":
            pending["interval"] = min(30, int(pending.get("interval") or 5) + 5)
            try:
                _write_json(_device_path(root_p), pending)
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "state": "signing_in",
                "state_label": f"等待完成微软帐号登录（验证码 {pending.get('user_code') or ''}）",
                "user_code": pending.get("user_code") or "",
                "verification_uri": pending.get("verification_uri") or "https://www.microsoft.com/link",
                "account": pending.get("account") or ""}
    try:
        _device_path(root_p).unlink()
    except OSError:
        pass
    if err in ("authorization_declined", "access_denied"):
        return {"ok": False, "state": "declined", "error": "你已在微软登录页取消了这次登录"}
    if err == "expired_token":
        return {"ok": False, "state": "expired", "error": "登录验证码已过期，请重新点『登录此微软帐号』获取新验证码"}
    detail = body.get("error_description") or err or f"HTTP {status}"
    return {"ok": False, "state": "error", "error": f"微软登录返回错误：{detail}"}


def copilot_poll_login(root: Optional[str | os.PathLike] = None, cfg: Optional[dict] = None) -> dict:
    return poll_device_login(root, cfg)


# ====================================================================== 浏览器授权码 + PKCE 登录（broker 客户端）
# 背景（实测 2026-12-28）：设备码客户端（CLIENT_ID）换来的令牌能拿到 sydney.readwrite 作用域，
# 但连 Copilot 聊天通道会被 403；只有 copilot.com 网页自己用的 broker 客户端（BROKER_CLIENT_ID）
# 走「授权码 + PKCE」换到的令牌才能握手成功。SPA 公共客户端不能做设备码，只能在已登录微软帐号的
# 浏览器里完成一次授权、把回调地址交回来换令牌。
def _browser_path(root_p: Path) -> Path:
    return root_p / BROWSER_REL


def _pkce_pair() -> tuple[str, str]:
    """生成 PKCE 的 code_verifier / code_challenge（S256，RFC 7636）。"""
    verifier = base64.urlsafe_b64encode(os.urandom(48)).decode("ascii").rstrip("=")
    return verifier, _pkce_challenge(verifier)


def _pkce_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")


def build_browser_authorize_url(verifier: str, state: str, *, prompt: str = "select_account") -> str:
    """拼出 copilot.com 同款 broker 授权链接（含 PKCE challenge，回跳 redirect_uri 为 copilot.com/spalanding）。"""
    challenge = _pkce_challenge(verifier)
    query = {
        "client_id": BROKER_CLIENT_ID,
        "response_type": "code",
        "redirect_uri": BROKER_REDIRECT_URI,
        "scope": CHAT_SCOPE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": prompt,
        "response_mode": "query",
        "state": state,
    }
    return f"{BROKER_AUTHORITY}/oauth2/v2.0/authorize?" + urllib.parse.urlencode(query)


def _pkce_pair_from_verifier(verifier: str) -> tuple[str, str]:
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    return verifier, challenge


def start_browser_login(root: Optional[str | os.PathLike] = None, cfg: Optional[dict] = None, *,
                        prompt: str = "select_account") -> dict:
    """生成一次 broker 授权码登录的链接（PKCE），把 verifier/state 暂存到 data/copilot/browser_login.json。

    在已登录微软帐号的浏览器里打开 authorize_url；浏览器回跳到 copilot.com/spalanding?code=...&state=...
    后，把整条地址或 code 交给 complete_browser_login()。没有浏览器环境时用 prompt="none" 可免手动选帐户。
    """
    root_p, _pcfg = _resolve_ctx(root, cfg)
    verifier, challenge = _pkce_pair()
    state = base64.urlsafe_b64encode(os.urandom(12)).decode("ascii").rstrip("=")
    now = time.time()
    _write_json(_browser_path(root_p), {"verifier": verifier, "state": state, "created_at": now,
                                        "expires_at": now + 600})
    url = build_browser_authorize_url(verifier, state, prompt=prompt)
    return {"ok": True, "state": state, "authorize_url": url, "redirect_uri": BROKER_REDIRECT_URI,
            "expires_in": 600,
            "instructions": ("在已登录微软帐号的浏览器里打开 authorize_url；跳转到 copilot.com/spalanding?code=... 后，"
                             "把整条回调地址（或其中的 code）交给 complete_browser_login()。")}


def _extract_auth_code(code_or_url: str) -> tuple[str, str]:
    """入参可以是整条回调 URL，也可以只是 code；返回 (code, state)。"""
    raw = str(code_or_url or "").strip()
    if "code=" in raw and ("?" in raw or "&" in raw):
        query = urllib.parse.urlsplit(raw).query if "://" in raw else raw.split("?", 1)[-1]
        parsed = urllib.parse.parse_qs(query)
        return (parsed.get("code") or [""])[0], (parsed.get("state") or [""])[0]
    return raw, ""


def complete_browser_login(code_or_url: str, root: Optional[str | os.PathLike] = None,
                           cfg: Optional[dict] = None, *, fallback_account: str = "") -> dict:
    """用 broker 授权码换令牌并保存（client_id 记为 BROKER_CLIENT_ID，后续 refresh 自动续期）。"""
    root_p, pcfg = _resolve_ctx(root, cfg)
    pending = _read_json(_browser_path(root_p))
    if not pending or not pending.get("verifier"):
        return {"ok": False, "state": "error",
                "error": "没有进行中的浏览器授权登录；请先调用 start_browser_login 生成授权链接"}
    code, state = _extract_auth_code(code_or_url)
    if not code:
        return {"ok": False, "state": "error", "error": "没有从回调地址里解析到授权码 code"}
    if pending.get("state") and state and state != pending["state"]:
        return {"ok": False, "state": "error", "error": "回调里的 state 与本次登录的 state 不一致，已拒绝换取令牌"}
    acct = str(fallback_account or pcfg.get("account") or "").strip()
    status, body = _http_post_form(BROKER_AUTHORITY + "/oauth2/v2.0/token", {
        "client_id": BROKER_CLIENT_ID,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": BROKER_REDIRECT_URI,
        "code_verifier": pending["verifier"],
    })
    if status != 200 or not body.get("access_token"):
        detail = body.get("error_description") or body.get("error") or f"HTTP {status}"
        return {"ok": False, "state": "error", "error": f"浏览器授权换令牌失败：{str(detail)[:300]}"}
    token = parse_token_response(body, acct)
    if not token or not token.get("oid"):
        return {"ok": False, "state": "error",
                "error": "微软已返回令牌，但无法解析帐号标识（oid）；请确认登录的是个人微软帐号"}
    token["client_id"] = BROKER_CLIENT_ID
    token["account"] = token.get("account") or acct
    save_token(root_p, token)
    try:
        _browser_path(root_p).unlink()
    except OSError:
        pass
    return {"ok": True, "state": "ready", "state_label": STATE_LABELS["ready"],
            "account": token["account"], "token_expires_at": token.get("expires_at")}


def open_login_window(root: Optional[str | os.PathLike] = None, cfg: Optional[dict] = None,
                      *, wait_ready_s: float = 0.0, account: str = "") -> dict:
    """开始微软帐号设备码登录（不会打开任何浏览器窗口）。

    返回验证码信息（state=signing_in）；随后用 poll_device_login / copilot_poll_login 查询结果。
    若 wait_ready_s > 0 则在这里阻塞等待，最多等 wait_ready_s 秒，成功则返回 state=ready。
    """
    root_p, pcfg = _resolve_ctx(root, cfg)
    res = start_device_login(root_p, cfg, account=account or str(pcfg.get("account") or ""))
    if not res.get("ok") or not wait_ready_s:
        return res
    deadline = time.time() + float(wait_ready_s)
    while time.time() < deadline:
        time.sleep(min(5.0, max(0.5, float(res.get("interval") or 5))))
        out = poll_device_login(root_p, cfg)
        if out.get("state") == "ready":
            return {**res, **out}
        if not out.get("ok"):
            return out
        res = {**res, **out}
    return res


def copilot_sign_out(root: Optional[str | os.PathLike] = None, cfg: Optional[dict] = None,
                     *, full: bool = True) -> dict:
    """退出登录：删除本地保存的令牌（access/refresh token）和未完成的设备码登录状态。

    `full=True` 时同时清理旧版本遗留的 Edge 私有配置目录 data/copilot_edge（里面可能存有旧 Cookie）。
    不会触碰你日常使用的浏览器。
    """
    root_p, _pcfg = _resolve_ctx(root, cfg)
    removed: list[str] = []
    for p in (_token_path(root_p), _device_path(root_p),
              root_p / LEGACY_STATE_REL):
        try:
            if p.exists():
                p.unlink()
                removed.append(str(p.relative_to(root_p)))
        except OSError:
            pass
    if full:
        legacy = root_p / LEGACY_PROFILE_REL
        try:
            if legacy.exists():
                shutil.rmtree(legacy, ignore_errors=True)
                removed.append(LEGACY_PROFILE_REL)
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "signed_out": True, "removed": removed,
            "profile_dir": str(root_p / LEGACY_PROFILE_REL)}


def close_browser(root: Optional[str | os.PathLike] = None, cfg: Optional[dict] = None) -> dict:
    """直连模式没有浏览器/后台进程，保留此函数只为兼容旧调用。"""
    return {"ok": True, "closed": 0, "note": "直连引擎不启动任何浏览器或后台进程"}


def import_edge_login(root: Optional[str | os.PathLike] = None, cfg: Optional[dict] = None) -> dict:
    """已废弃：直连模式不依赖 Edge 浏览器，请直接在设置中心『登录此微软帐号』。"""
    return {"ok": False, "copied": [],
            "error": "直连引擎不依赖 Edge 浏览器：请在 AmikaNG 设置中心点『登录此微软帐号』用设备码登录"}


# ====================================================================== 状态
def copilot_status(root: Optional[str | os.PathLike] = None, cfg: Optional[dict] = None,
                   *, probe: bool = True) -> dict:
    """查看 Copilot 登录状态与令牌有效期（纯本地读取，不发网络请求、不开任何窗口/浏览器）。"""
    root_p, pcfg = _resolve_ctx(root, cfg)
    token = load_token(root_p)
    info: dict = {
        "name": PROVIDER_NAME, "type": PROVIDER_NAME, "model_id": "copilot",
        "mode": "copilot", "mode_label": "Microsoft Copilot（自研直连）",
        "url": str(pcfg.get("url") or DEFAULT_URL),
        "transport": "direct_ws", "login_mode": "device_code",
        "headless": True, "browser_running": False,
        "model": normalize_model_id(pcfg.get("model")),
        "model_label": model_info(pcfg.get("model"))["label"],
        "model_tone": model_info(pcfg.get("model"))["tone"],
        "logged_in": False, "state": "not_started", "state_label": STATE_LABELS["not_started"],
        "account": str(pcfg.get("account") or ""),
        "token_path": str(_token_path(root_p)),
        "token_expires_at": None, "token_remaining_s": 0, "has_refresh_token": False,
        "pending_login": False,
    }
    if token.get("oid") and (token.get("access_token") or token.get("refresh_token")):
        expires = float(token.get("expires_at") or 0)
        info.update({
            "logged_in": True, "state": "ready", "state_label": STATE_LABELS["ready"],
            "account": token.get("account") or info["account"],
            "token_expires_at": expires or None,
            "token_remaining_s": max(0, int(expires - time.time())),
            "has_refresh_token": bool(token.get("refresh_token")),
        })
        return info
    pending = device_login_status(root_p)
    if pending.get("pending"):
        info.update({
            "logged_in": False, "state": "signing_in",
            "state_label": f"等待完成微软帐号登录（验证码 {pending.get('user_code')}）",
            "pending_login": True, "user_code": pending.get("user_code"),
            "verification_uri": pending.get("verification_uri"),
            "account": pending.get("account") or info["account"],
        })
        return info
    info.update({"logged_in": False, "state": "need_login", "state_label": STATE_LABELS["need_login"]})
    return info


# ====================================================================== SignalR 协议
def _client_info(session_id: str, entry: str = "copilotcom") -> dict:
    # 付费消费者通道（copilot.cloud.microsoft / M365 Copilot 应用）自报的是 ccmcopilot-* 身份，
    # 用 copilotcom-* 身份发帧会被服务端软拒绝（Sorry, I wasn't able to respond to that.）。
    premium = str(entry or "").strip().lower() in {"premium", "ccmcopilot", "m365"}
    return {
        "clientPlatform": "ccmcopilot-web" if premium else "copilotcom-web",
        "clientAppName": "Office",
        "clientEntrypoint": "ccmcopilot-officeweb" if premium else "copilotcom-officeweb",
        "clientSessionId": session_id,
        "ProductCategory": "Chat",
        "clientAppType": "Web",
        "productEntryPoint": "ChatPanel",
        "deviceOS": "Windows",
        "deviceType": "Desktop",
        "clientPlatformVersion": "10",
    }


# 实测：locationInfo.timeZone 必须是 IANA 名称（如 Europe/Moscow）。Windows 上
# time.tzname 返回的是本地化名称（例如“俄罗斯 TZ 2 标准时间”），服务端会直接软拒绝
# （Sorry, I wasn't able to respond to that.），所以这里按 UTC 偏移映射到 IANA。
_IANA_BY_OFFSET = {
    -10: "Pacific/Honolulu", -8: "America/Los_Angeles", -7: "America/Denver",
    -6: "America/Chicago", -5: "America/New_York", -4: "America/Halifax",
    -3: "America/Sao_Paulo", 0: "Europe/London", 1: "Europe/Berlin", 2: "Europe/Kaliningrad",
    3: "Europe/Moscow", 4: "Asia/Dubai", 5: "Asia/Karachi", 5.5: "Asia/Kolkata",
    6: "Asia/Dhaka", 7: "Asia/Bangkok", 8: "Asia/Shanghai", 9: "Asia/Tokyo",
    10: "Australia/Sydney", 12: "Pacific/Auckland",
}


def _iana_timezone(offset_hours: float) -> str:
    env = str(os.environ.get("AMIKA_COPILOT_TZ") or "").strip()
    if env:
        return env
    key = round(float(offset_hours) * 2) / 2
    return _IANA_BY_OFFSET.get(key, "UTC")


def _location_info() -> dict:
    off = time.localtime().tm_gmtoff or 0
    hours = off / 3600.0
    value = int(hours) if float(hours).is_integer() else hours
    return {"timeZoneOffset": value, "timeZone": _iana_timezone(hours)}


def encode_record(record: dict) -> str:
    return json.dumps(record, ensure_ascii=False) + RECORD_SEPARATOR


HANDSHAKE_TEXT = encode_record({"protocol": "json", "version": 1})
PING_TEXT = encode_record({"type": 6})


def chat_frame(text: str, request_id: str, session_id: str, start_of_session: bool,
               model: object = None, *, thinking_level: Optional[str] = None,
               scenario: Optional[str] = None, license_type: Optional[str] = None) -> dict:
    """构造一帧 SignalR ``chat`` 调用（发送一条用户消息）。

    ``model`` 为模型目录 id 或别名（缺省 auto）；它决定聊天帧的 ``tone`` 与该模型可选的 ``thinkingLevel``。
    帧内其余结构与线上抓包保持一致；``tone`` / ``scenario`` / ``licenseType`` 的解析见 resolve_model_routing()。
    """
    client_info = _client_info(session_id)
    routing = resolve_model_routing(model, scenario=scenario, license_type=license_type,
                                    thinking_level=thinking_level)
    premium = str(routing["scenario"]) == SCENARIO_PREMIUM_CONSUMER
    client_info = _client_info(session_id, "premium" if premium else "copilotcom")
    argument = {
        "source": "officeweb",
        "clientCorrelationId": request_id,
        "sessionId": session_id,
        "optionsSets": PREMIUM_OPTIONS_SETS if premium else OPTIONS_SETS,
        "streamingMode": "ConciseWithPadding",
        "options": {},
        "extraExtensionParameters": {},
        "allowedMessageTypes": PREMIUM_ALLOWED_MESSAGE_TYPES if premium else ALLOWED_MESSAGE_TYPES,
        "sliceIds": [],
        "threadLevelGptId": {},
        "requestId": request_id,
        "traceId": request_id,
        "isStartOfSession": start_of_session,
        "clientInfo": client_info,
        "message": {
            "author": "user",
            "inputMethod": "Keyboard",
            "text": text,
            "entityAnnotationTypes": ["People", "File", "Event", "Email", "TeamsMessage"],
            "requestId": request_id,
            "locationInfo": _location_info(),
            "locale": "zh-cn" if premium else "en-us",
            "messageType": "Chat",
            "experienceType": "Default",
            "adaptiveCards": [],
            "clientPreferences": {"executionControls": {"web": {}, "work": {}}},
            "connectedFederatedConnections": ["dummyId"],
            "clientInfo": client_info,
        },
        "plugins": [{"Id": "BingWebSearch", "Source": "BuiltIn"}],
        "isSbsSupported": True,
        "tone": routing["tone"],
        **({"thinkingLevel": routing["thinking_level"]} if routing.get("thinking_level") else {}),
        "renderReferencesBehindEOS": True,
        "disconnectBehavior": "continue",
    }
    if premium:
        argument["gpts"] = PREMIUM_GPTS
        argument["adsPreferences"] = AD_PREFERENCES
    return {
        "arguments": [argument],
        "invocationId": "0",
        "target": "chat",
        "type": 4,
    }


def build_chat_url(access_token: str, oid: str, conversation_id: str, request_id: str, session_id: str,
                   *, tenant: str = MSA_TENANT, scenario: Optional[str] = None,
                   license_type: Optional[str] = None) -> str:
    query = {
        "chatsessionid": request_id,
        "XRoutingParameterSessionKey": oid,
        "clientrequestid": request_id,
        "X-SessionId": session_id,
        "ConversationId": conversation_id,
        "access_token": access_token,
        "variants": VARIANTS,
        **HUB_PARAMS,
    }
    if scenario:
        query["scenario"] = str(scenario)
    if license_type:
        query["licenseType"] = str(license_type)
    return (CHATHUB_URL.format(oid=oid, tenant=tenant) + "?"
            + urllib.parse.urlencode(query, quote_via=urllib.parse.quote, safe=","))


def _is_bot_reply(message: dict) -> bool:
    return (message.get("author") == "bot"
            and message.get("messageType") in (None, "Chat")
            and isinstance(message.get("text"), str)
            and message.get("contentOrigin") != "EarlyProgress"
            and message.get("contentType") != "EarlyProgress")


class TurnParser:
    """把一轮对话的 SignalR 记录解析成增量回复文本。

    回复先以一个带开头文本的 update 到达，随后是 writeAtCursor 增量，最后是完整快照
    （isLastUpdate 的 update 与 type=2 的最终 item）。快照只补齐增量没发过的部分，避免重复。
    """

    def __init__(self) -> None:
        self.text = ""
        self.conversation_id: Optional[str] = None
        self.done = False
        self.error: Optional[str] = None
        self.started_at = time.time()

    def feed(self, record: dict) -> list[str]:
        if not isinstance(record, dict):
            return []
        kind = record.get("type")
        if kind == 1 and record.get("target") == "update":
            chunks: list[str] = []
            for arg in record.get("arguments") or []:
                if isinstance(arg, dict):
                    chunks.extend(self._update(arg))
            return chunks
        if kind == 2:
            item = record.get("item") or {}
            self._note_conversation(item)
            result = item.get("result") or {}
            if result.get("value") not in (None, "Success"):
                self.error = result.get("message") or result.get("value")
            replies = [m["text"] for m in item.get("messages") or [] if isinstance(m, dict) and _is_bot_reply(m)]
            return self._sync(replies[-1]) if replies else []
        if kind == 3:
            if record.get("error"):
                self.error = record["error"]
            self.done = True
        elif kind == 7:
            self.error = record.get("error") or "Microsoft Copilot 关闭了聊天通道"
            self.done = True
        return []

    def _update(self, arg: dict) -> list[str]:
        self._note_conversation(arg)
        chunks: list[str] = []
        delta = arg.get("writeAtCursor")
        if isinstance(delta, str) and delta:
            self.text += delta
            chunks.append(delta)
        for message in arg.get("messages") or []:
            if isinstance(message, dict) and _is_bot_reply(message):
                chunks.extend(self._sync(message["text"]))
        return chunks

    def _sync(self, full: str) -> list[str]:
        if not isinstance(full, str) or not full.startswith(self.text):
            return []
        new = full[len(self.text):]
        self.text = full
        return [new] if new else []

    def _note_conversation(self, obj: dict) -> None:
        if not self.conversation_id and isinstance(obj, dict) and obj.get("conversationId"):
            self.conversation_id = str(obj.get("conversationId"))


# ====================================================================== 最小 WebSocket（wss，标准库）
class WsError(Exception):
    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class WsClosed(WsError):
    pass


class DirectWebSocket:
    """RFC 6455 客户端最小实现：wss/TLS + 文本帧 + ping/pong/close，只用标准库 socket/ssl。"""

    def __init__(self, url: str, timeout: float = 30.0, extra_headers: Optional[dict] = None):
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        port = parts.port or (443 if parts.scheme == "wss" else 80)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        raw = netguard.tcp_connect(host, port, timeout=timeout)  # 走 CONNECT 隧道，不直连
        if parts.scheme == "wss":
            raw = _ssl_context().wrap_socket(raw, server_hostname=host)
        raw.settimeout(timeout)
        self.sock = raw
        self._buf = bytearray()
        self._lock = threading.Lock()
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {host}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
            "Origin: https://copilot.com",
            f"User-Agent: {_UA}",
            "Accept-Language: zh-CN,zh;q=0.9,en;q=0.8",
        ]
        for k, v in (extra_headers or {}).items():
            lines.append(f"{k}: {v}")
        try:
            self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("utf-8"))
            header = b""
            while b"\r\n\r\n" not in header:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise WsError("WebSocket 握手期间连接被服务器关闭")
                header += chunk
                if len(header) > 65536:
                    raise WsError("WebSocket 握手响应头过大")
        except Exception:
            try:
                self.sock.close()
            except Exception:  # noqa: BLE001
                pass
            raise
        head, rest = header.split(b"\r\n\r\n", 1)
        self._buf.extend(rest)
        status_line = head.split(b"\r\n", 1)[0].decode("latin1", "replace")
        code = 0
        try:
            code = int(status_line.split()[1])
        except Exception:  # noqa: BLE001
            pass
        if code != 101:
            try:
                self.sock.close()
            except Exception:  # noqa: BLE001
                pass
            raise WsError(f"WebSocket 握手失败: {status_line[:120]}", status=code)

    def _recv_exact(self, n: int, deadline: Optional[float] = None) -> bytes:
        while len(self._buf) < n:
            if deadline is not None:
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise TimeoutError("WebSocket 读取超时")
                self.sock.settimeout(max(0.05, remaining))
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise WsClosed("WebSocket 连接已关闭")
            self._buf.extend(chunk)
        data = bytes(self._buf[:n])
        del self._buf[:n]
        return data

    def _send_frame(self, opcode: int, payload: bytes = b"") -> None:
        header = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n <= 0xFFFF:
            header.append(0x80 | 126)
            header.extend(struct.pack(">H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack(">Q", n))
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        with self._lock:
            self._send_frame(0x1, text.encode("utf-8"))

    def recv_text(self, timeout: Optional[float] = None) -> str:
        deadline = (time.time() + float(timeout)) if timeout is not None else None
        frames: list[bytes] = []
        while True:
            b0, b1 = self._recv_exact(2, deadline)
            fin = bool(b0 & 0x80)
            opcode = b0 & 0x0F
            masked = bool(b1 & 0x80)
            ln = b1 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._recv_exact(2, deadline))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._recv_exact(8, deadline))[0]
            mask = self._recv_exact(4, deadline) if masked else None
            payload = self._recv_exact(ln, deadline) if ln else b""
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:  # ping -> pong
                with self._lock:
                    self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x8:
                raise WsClosed("WebSocket 已被对端关闭")
            if opcode in (0x0, 0x1, 0x2):
                frames.append(payload)
                if fin:
                    return b"".join(frames).decode("utf-8", errors="replace")

    def close(self) -> None:
        try:
            with self._lock:
                self._send_frame(0x8, b"")
        except Exception:  # noqa: BLE001
            pass
        try:
            self.sock.close()
        except Exception:  # noqa: BLE001
            pass


# ====================================================================== 消息压缩
_EMPTY_ACK_RE = re.compile(
    r"(已了解|明白了|明白啦|明白了！|收到。|好的，我已了解|好的，以上"
    r"|还没有看到具体任务|请继续发送|请继续提供|请告诉我你需要|请直接把?你希望我完成"
    r"|请把你希望我完成的任务|等待你的任务|只在收到任务后)"
)


def flatten_messages(messages: list, *, max_chars: int = 12000) -> str:
    """把 OpenAI 风格的 messages 列表压平成一段发给 Copilot 的文本。"""
    system_parts: list[str] = []
    turns: list[tuple[str, str]] = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "user").strip().lower()
        content = m.get("content")
        if isinstance(content, list):
            content = "\n".join(str(p.get("text") if isinstance(p, dict) else p) for p in content if p is not None)
        text = str(content or "").strip()
        if not text:
            continue
        if role == "system":
            system_parts.append(text)
        elif role == "assistant":
            # 丢掉"明白/已了解…请发送具体任务"这类空确认：它们会把模型带进复读循环
            if _EMPTY_ACK_RE.search(text) and len(text) <= 400:
                continue
            turns.append(("助手", text))
        else:
            turns.append(("用户", text))
    if not turns:
        turns = [("用户", "（空消息）")]
    if len(turns) == 1 and turns[0][0] == "用户" and not system_parts:
        prompt = turns[0][1]
    else:
        lines: list[str] = []
        last_who, last_text = turns[-1]
        # 预算：最后一条用户消息必须完整保留，否则模型看不到问题只会反问要任务
        last_budget = min(3000, max(600, max_chars // 4))
        if len(last_text) > last_budget:
            last_text = last_text[:last_budget] + "\n…（已截断）"
        if len(turns) > 1:
            room = max_chars - len(last_text) - 600
            picked: list[str] = []
            for who, text in reversed(turns[:-1]):
                piece = f"{who}：{text}"
                if len(piece) > 1200:
                    piece = piece[:1200] + "…（已截断）"
                if len(piece) + 1 > room:
                    break
                room -= len(piece) + 1
                picked.append(piece)
            if picked:
                lines.append("【较早的消息·只需理解，不必逐条回应】")
                lines.extend(reversed(picked))
                lines.append("")
        if last_who == "用户":
            lines.append("【需要你回复的这一条】")
            lines.append(last_text)
        else:
            lines.append(f"{last_who}：{last_text}")
        prompt = "\n".join(lines)
    if system_parts:
        # 系统侧常常是几万字的智能体/工具手册，只留开头这部分定位，别挤掉用户问题
        sys_text = "\n".join(system_parts)
        sys_budget = min(4000, max(500, max_chars // 3))
        if len(sys_text) > sys_budget:
            sys_text = sys_text[:sys_budget] + "\n…（背景设定已截断）"
        prompt = "【背景设定·不需要回应对它】\n" + sys_text + "\n\n" + prompt
    if len(turns) > 1 or system_parts:
        # 上面往往是"编码智能体+工具"的设定，纯聊天通道会把它当任务书，只会反问要任务。
        prompt += "\n\n（回应用户上面这一条：寒暄或提问就直接答；没提出任务就不要反问要任务。）"
    if len(prompt) > max_chars * 2:
        prompt = prompt[: max_chars * 2 - 40] + "\n…（内容过长已截断）"
    return prompt


# ====================================================================== 后端
_ROOT_LOCKS: dict[str, threading.Lock] = {}
_ROOT_LOCKS_GUARD = threading.Lock()


def _lock_for(root: Path) -> threading.Lock:
    key = str(root.resolve()) if root.exists() else str(root)
    with _ROOT_LOCKS_GUARD:
        lock = _ROOT_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _ROOT_LOCKS[key] = lock
        return lock


_CITE_RE = re.compile(r"[\ue000-\uf8ff]|cite\s*turn\d+[a-z]*\d*|\bturn\d+(?:search|news|web|image)\d*\b|(?<=[\u4e00-\u9fff])cite")


def clean_citations(text: object) -> str:
    """清掉 Copilot 正文里的检索引用标记（\ue200cite\ue202turn1search1\ue201 这类），
    不然用户会看到 "cite turn1search1" 这种噪声。"""
    out = _CITE_RE.sub("", str(text or "")).replace("  ", " ").strip()
    # 引用标记有时会被拆成单独一块 delta（"cite" / "cite；"），这里兜住
    if re.fullmatch(r"cite\s*[；;。,，]?", out or ""):
        return ""
    return out


class CopilotDirectBackend:
    """把 Microsoft Copilot（自研直连引擎）包装成 AmikaNG 的推理后端。"""

    provider_type = "copilot"
    model_id = "copilot"

    def __init__(self, name: str = PROVIDER_NAME, cfg: Optional[dict] = None, *,
                 root: Optional[str | os.PathLike] = None, ws_factory=None, **_: object):
        self.name = name or PROVIDER_NAME
        self.cfg = dict(cfg or {})
        self.root = Path(root) if root is not None else _default_root()
        self.model_choice = normalize_model_id(self.cfg.get("model"))
        self.model = "copilot" if self.model_choice == AUTO_MODEL else self.model_choice
        self.model_label = model_info(self.model_choice)["label"]
        self.tone = model_info(self.model_choice)["tone"]
        self.scenario_override = str(self.cfg.get("scenario") or "").strip()
        self.license_override = str(self.cfg.get("license_type") or "").strip()
        self.thinking_level = str(self.cfg.get("thinking_level") or "").strip()
        self.url = str(self.cfg.get("url") or DEFAULT_URL)
        self.timeout = float(self.cfg.get("response_timeout_s") or self.cfg.get("timeout_s") or 180)
        self.idle_timeout = float(self.cfg.get("idle_timeout_s") or 120)
        self._ws_factory = ws_factory
        self._last_error: Optional[str] = None
        self._last_ok_at: Optional[float] = None
        self._last_state: str = "not_started"

    # ------------------------------------------------------------ 状态
    def status(self) -> dict:
        info = copilot_status(self.root, {"providers": [self.cfg]})
        info.update({
            "name": self.name, "type": self.provider_type,
            "loaded": self._last_ok_at is not None or bool(info.get("logged_in")),
            "last_error": self._last_error, "last_ok_at": self._last_ok_at,
        })
        if self._last_error and not info.get("logged_in"):
            info["state"] = "need_login"
        return info

    # ------------------------------------------------------------ 调用
    def _connect(self, url: str):
        # 网络层抖动（SSL UNEXPECTED_EOF 等）重试一次；鉴权错误不重试。
        last_exc: Optional[BaseException] = None
        for attempt in range(2):
            try:
                if self._ws_factory is not None:
                    return self._ws_factory(url)
                return DirectWebSocket(url, timeout=30.0)
            except WsError as exc:
                if exc.status in (401, 403):
                    raise _AuthExpired(str(exc)) from exc
                last_exc = exc
            except _AuthExpired:
                raise
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
            if attempt == 0:
                time.sleep(1.0)
        if isinstance(last_exc, WsError):
            raise BackendUnavailable(f"连接 Microsoft Copilot 聊天通道失败：{last_exc}") from last_exc
        raise BackendUnavailable(
            f"连接 Microsoft Copilot 聊天通道失败：{type(last_exc).__name__}: {last_exc}") from last_exc

    def _raise_protocol_error(self, error: object) -> None:
        message = str(error)
        lowered = message.lower()
        if any(w in lowered for w in ("challenge", "captcha", "turnstile")):
            raise BackendUnavailable(f"Microsoft Copilot 要求人工验证：{message}")
        if any(w in lowered for w in ("unauthorized", "token", "authentication")):
            raise _AuthExpired(message)
        raise BackendError(f"Microsoft Copilot 返回错误：{message}")

    def _run_once(self, token: dict, prompt: str, on_delta=None, *,
                  model_choice: Optional[str] = None, thinking_level: Optional[str] = None) -> str:
        request_id = str(uuid.uuid4())
        session_id = str(uuid.uuid4())
        conversation_id = str(uuid.uuid4())
        use_model = model_choice or self.model_choice
        use_thinking = self.thinking_level if thinking_level is None else thinking_level
        routing = resolve_model_routing(use_model, scenario=self.scenario_override,
                                        license_type=self.license_override,
                                        thinking_level=use_thinking)
        url = build_chat_url(token["access_token"], str(token["oid"]), conversation_id,
                             request_id, session_id, scenario=routing["scenario"],
                             license_type=routing["license_type"])
        ws = self._connect(url)
        try:
            ws.send_text(HANDSHAKE_TEXT)
            ws.send_text(PING_TEXT)
            ws.send_text(encode_record(chat_frame(prompt, request_id, session_id, True,
                                                  model=use_model,
                                                  thinking_level=use_thinking,
                                                  scenario=self.scenario_override,
                                                  license_type=self.license_override)))
            parser = TurnParser()
            buffer = ""
            overall_deadline = time.time() + self.timeout
            while not parser.done:
                now = time.time()
                if now >= overall_deadline:
                    raise BackendUnavailable(f"等待 Microsoft Copilot 回复超时（{self.timeout:.0f}s）")
                deadline = min(overall_deadline, now + self.idle_timeout)
                try:
                    frame = ws.recv_text(timeout=max(0.1, deadline - now))
                except TimeoutError:
                    if time.time() >= overall_deadline:
                        raise BackendUnavailable(f"等待 Microsoft Copilot 回复超时（{self.timeout:.0f}s）")
                    raise BackendUnavailable(
                        f"Microsoft Copilot 聊天通道 {self.idle_timeout:.0f} 秒没有返回数据")
                except WsClosed:
                    break
                except WsError as exc:
                    if exc.status in (401, 403):
                        raise _AuthExpired(str(exc)) from exc
                    raise BackendUnavailable(f"读取 Microsoft Copilot 回复失败：{exc}") from exc
                except Exception as exc:  # noqa: BLE001
                    raise BackendUnavailable(
                        f"读取 Microsoft Copilot 回复失败：{type(exc).__name__}: {exc}") from exc
                buffer += frame
                parts = buffer.split(RECORD_SEPARATOR)
                buffer = parts.pop()
                for part in parts:
                    part = part.strip()
                    if not part:
                        continue
                    try:
                        obj = json.loads(part)
                    except ValueError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    for delta in parser.feed(obj):
                        if on_delta is not None and delta:
                            on_delta(delta)
                    if parser.error:
                        self._raise_protocol_error(parser.error)
            text = parser.text
            self._last_ok_at = time.time()
            self._last_state = "ready"
            self._last_error = None
            return text
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass

    def _run(self, prompt: str, on_delta=None, *, model_choice: Optional[str] = None,
             thinking_level: Optional[str] = None) -> str:
        with _lock_for(self.root):
            last_exc: Optional[Exception] = None
            for attempt in (0, 1):
                try:
                    token = ensure_access_token(self.root, {"providers": [self.cfg]}, force=(attempt == 1))
                    return self._run_once(token, prompt, on_delta, model_choice=model_choice,
                                          thinking_level=thinking_level)
                except CopilotAuthRequired as exc:
                    self._last_error = str(exc)
                    raise
                except _AuthExpired as exc:
                    last_exc = exc
                    continue
            self._last_error = f"Microsoft Copilot 拒绝了登录令牌：{last_exc}"
            raise CopilotAuthRequired(
                "Microsoft Copilot 拒绝了登录令牌（可能已过期或被撤销）：请在 AmikaNG 设置中心 →『AI 接口』→ "
                "Microsoft Copilot 区域重新点『登录此微软帐号』；或运行：python -m amika_ng copilot login")

    # ------------------------------------------------------------ 对外接口
    def _call_model_choice(self, requested: object) -> Optional[str]:
        """把单次调用传入的 model 归一成目录 id；未传或无法识别时返回 None（用实例默认）。"""
        if requested is None:
            return None
        raw = str(requested).strip()
        if not raw:
            return None
        norm = normalize_model_id(raw)
        if norm != AUTO_MODEL:
            return norm
        # 明确写了 auto / copilot 等才覆盖成 auto；未知写法忽略
        low = raw.lower().replace("_", "-").replace(" ", "-")
        if low in ("auto", "automatic", "copilot", "m365-copilot", "magic", "自动", "默认"):
            return AUTO_MODEL
        return None

    def chat(self, messages, *, max_tokens: Optional[int] = None, temperature: Optional[float] = None,
             tools: Optional[list] = None, **kwargs: object) -> ChatResult:
        prompt = flatten_messages(messages)
        override_model = self._call_model_choice(kwargs.get("model"))
        use_model = override_model or self.model_choice
        override_thinking = kwargs.get("thinking_level")
        use_thinking = (str(override_thinking).strip() if override_thinking else self.thinking_level)
        text = clean_citations(self._run(prompt, model_choice=use_model, thinking_level=use_thinking) or "")
        usage = {"prompt_tokens": max(1, len(prompt) // 3), "completion_tokens": max(1, len(text) // 3),
                 "total_tokens": max(1, len(prompt) // 3) + max(1, len(text) // 3)}
        routing = resolve_model_routing(use_model, scenario=self.scenario_override,
                                        license_type=self.license_override,
                                        thinking_level=use_thinking)
        model_id = "copilot" if use_model == AUTO_MODEL else use_model
        return ChatResult(content=text, finish_reason="stop", usage=usage, model=model_id,
                          raw={"provider": "copilot", "transport": "direct_ws",
                               "model": use_model, "tone": routing["tone"],
                               "scenario": routing["scenario"], "license_type": routing["license_type"],
                               "thinking_level": routing.get("thinking_level") or ""})

    def stream_chat(self, messages, *, max_tokens: Optional[int] = None, temperature: Optional[float] = None,
                    tools: Optional[list] = None, **kwargs: object) -> Iterator[StreamChunk]:
        prompt = flatten_messages(messages)
        override_model = self._call_model_choice(kwargs.get("model"))
        use_model = override_model or self.model_choice
        override_thinking = kwargs.get("thinking_level")
        use_thinking = (str(override_thinking).strip() if override_thinking else self.thinking_level)
        out_model = "copilot" if use_model == AUTO_MODEL else use_model
        queue: list[str] = []
        done_evt = threading.Event()
        state: dict = {"err": None}

        def cb(delta: str) -> None:
            queue.append(delta)

        def worker() -> None:
            try:
                state["text"] = self._run(prompt, on_delta=cb, model_choice=use_model,
                                          thinking_level=use_thinking)
            except Exception as exc:  # noqa: BLE001
                state["err"] = exc
            finally:
                done_evt.set()

        th = threading.Thread(target=worker, name="amika-copilot-stream", daemon=True)
        th.start()
        first_sent = False
        while True:
            while queue:
                delta = queue.pop(0)
                first_sent = True
                piece = clean_citations(delta)
                if not piece:
                    continue
                yield StreamChunk(delta=piece, model=out_model)
            if done_evt.is_set() and not queue:
                break
            if state["err"] is not None and not first_sent and not queue:
                err = state["err"]
                if isinstance(err, (BackendUnavailable, BackendError)):
                    raise err
                raise BackendUnavailable(str(err))
            time.sleep(0.05)
        if state["err"] is not None and not first_sent:
            err = state["err"]
            if isinstance(err, (BackendUnavailable, BackendError)):
                raise err
            raise BackendUnavailable(str(err))
        yield StreamChunk(done=True, finish_reason="stop", model=out_model,
                          usage={"prompt_tokens": max(1, len(prompt) // 3),
                                 "completion_tokens": max(1, len(str(state.get("text") or "")) // 3),
                                 "total_tokens": 0})

    # ------------------------------------------------ 模型目录（OpenAI 兼容层用）
    def list_models(self) -> list[dict]:
        """把整个 Copilot 模型选择器（自动 / Claude 三档 / GPT 两档）暴露成独立模型 id。"""
        logged_in = bool(copilot_status(self.root, {"providers": [self.cfg]}).get("logged_in"))
        rows: list[dict] = []
        for m in COPILOT_MODELS:
            mid = "copilot" if m["id"] == AUTO_MODEL else m["id"]
            rows.append({
                "id": mid,
                "provider": self.name,
                "type": self.provider_type,
                "active": mid == (self.model or "copilot"),
                "loaded": logged_in,
                "label": m["display"],
                "vendor": m["vendor"],
                "group": m["group"],
                "desc": m["desc"],
                "credits": bool(m.get("credits")),
            })
        return rows

    def owns_model(self, model: object) -> bool:
        """判断某个模型 id/别名是否属于 Copilot 目录（供 router 精确路由）。"""
        raw = str(model or "").strip().lower()
        if not raw:
            return False
        if raw in ("copilot", self.name.lower()):
            return True
        return raw in _MODEL_ALIASES

    def close(self) -> None:
        # 直连模式没有长连接/浏览器需要关闭，每次对话独立建立 WebSocket 并在结束时关闭
        return None


# 兼容旧名字（router / settings_ui / cli 里仍可能用 CopilotEdgeBackend 这个名字）
CopilotEdgeBackend = CopilotDirectBackend
CopilotDirect = CopilotDirectBackend


def ask(root: Optional[str | os.PathLike] = None, cfg: Optional[dict] = None, prompt: str = "你好",
        model: Optional[str] = None) -> str:
    """便捷函数：用当前配置的 Copilot 直连后端发一句话并返回回答。``model`` 可临时指定模型（不改配置）。"""
    root_p, pcfg = _resolve_ctx(root, cfg)
    if model:
        pcfg = dict(pcfg)
        pcfg["model"] = normalize_model_id(model)
    backend = CopilotDirectBackend(PROVIDER_NAME, pcfg, root=root_p)
    try:
        return backend.chat([{"role": "user", "content": prompt}]).content
    finally:
        backend.close()


__all__ = [
    "PROVIDER_NAME", "COPILOT_TYPES", "DEFAULT_URL", "STATE_LABELS", "CopilotAuthRequired",
    "CopilotDirectBackend", "CopilotEdgeBackend", "CopilotDirect", "TurnParser", "DirectWebSocket",
    "WsError", "WsClosed", "parse_token_response", "load_token", "save_token", "refresh_access_token",
    "ensure_access_token", "start_device_login", "poll_device_login", "device_login_status",
    "copilot_poll_login", "open_login_window", "copilot_sign_out", "copilot_status", "close_browser",
    "start_browser_login", "complete_browser_login", "build_browser_authorize_url",
    "import_edge_login", "flatten_messages", "chat_frame", "build_chat_url", "encode_record", "ask",
    "AUTO_MODEL", "COPILOT_MODELS", "SCENARIO_FREE", "SCENARIO_INCLUDED", "SCENARIO_PAID",
    "LICENSE_FREE", "LICENSE_INCLUDED", "LICENSE_PAID",
    "normalize_model_id", "model_info", "copilot_model_list", "resolve_model_routing",
]