"""兼容模块：Microsoft Copilot 后端已改为自研直连引擎（不依赖 Edge / 浏览器 / 第三方库）。

0.6.1 之前这里通过本机 Edge + CDP 驱动 copilot.com 页面；现在实际实现在
``amika_ng.backends.copilot_direct``：
  * 登录：OAuth 2.0 设备码流程（设置中心『登录此微软帐号』显示验证码，手机/任意浏览器输入一次即可）；
  * 对话：直连 Copilot 官方 SignalR WebSocket 聊天通道（substrate.office.com），纯 Python 标准库；
  * 不启动任何浏览器窗口或后台进程。

本文件只做名称兼容转发，router / settings_ui / cli / 测试仍可从 copilot_edge 导入。
"""
from .copilot_direct import (  # noqa: F401
    ALLOWED_MESSAGE_TYPES,
    AUTO_MODEL,
    CHAT_SCOPE,
    CLIENT_ID,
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
    build_chat_url,
    chat_frame,
    close_browser,
    copilot_model_list,
    copilot_poll_login,
    copilot_sign_out,
    copilot_status,
    device_login_status,
    encode_record,
    ensure_access_token,
    flatten_messages,
    import_edge_login,
    load_token,
    model_info,
    normalize_model_id,
    open_login_window,
    parse_token_response,
    poll_device_login,
    refresh_access_token,
    resolve_model_routing,
    save_token,
    start_device_login,
)
from .copilot_direct import _resolve_ctx  # noqa: F401  (兼容旧测试 / 旧调用)
from .copilot_direct import __all__ as __all__  # noqa: F401