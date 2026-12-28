"""兼容模块：Microsoft Copilot 后端为自研直连引擎（不依赖 Edge / 浏览器 / 第三方库）。

0.6.1 之前这里通过本机 Edge + CDP 驱动 copilot.com 页面；现在实际实现在
``amika_ng.backends.copilot_direct``：
  * 登录：浏览器授权码 + PKCE（copilot.com 网页同款 broker 客户端），设置中心『登录此微软帐号』生成授权链接；
  * 对话：直连 Copilot 官方 SignalR WebSocket 聊天通道（substrate.office.com），纯 Python 标准库；
  * 不启动任何后台进程。

本文件只做名称兼容转发，router / settings_ui / cli / 测试仍可从 copilot_edge 导入。
"""
from .copilot_direct import (  # noqa: F401
    ALLOWED_MESSAGE_TYPES,
    AUTO_MODEL,
    BROKER_CLIENT_ID,
    CHAT_SCOPE,
    COPILOT_MODELS,
    COPILOT_TYPES,
    DEFAULT_URL,
    HUB_PARAMS,
    LICENSE_FREE,
    LICENSE_INCLUDED,
    LICENSE_PAID,
    MSA_TENANT,
    OPTIONS_SETS,
    PROVIDER_NAME,
    RECORD_SEPARATOR,
    SCENARIO_FREE,
    SCENARIO_INCLUDED,
    SCENARIO_PAID,
    STATE_LABELS,
    VARIANTS,
    CopilotAuthRequired,
    CopilotDirect,
    CopilotDirectBackend,
    CopilotEdgeBackend,
    DirectWebSocket,
    TurnParser,
    WsClosed,
    WsError,
    ask,
    build_browser_authorize_url,
    build_chat_url,
    chat_frame,
    complete_browser_login,
    copilot_model_list,
    copilot_sign_out,
    copilot_status,
    encode_record,
    ensure_access_token,
    flatten_messages,
    load_token,
    model_info,
    normalize_model_id,
    parse_token_response,
    refresh_access_token,
    resolve_model_routing,
    save_token,
    start_browser_login,
)
from .copilot_direct import __all__ as __all__  # noqa: F401