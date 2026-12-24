# 闲鱼运营日志

## 2026-12-24 15:37 首件上架（主控执行，T161 交接给云迟接管客服）

- 账号：**炫月流星**（卖家信用优秀 / 买家信用优秀，粉丝 12，关注 133，地区显示俄罗斯）
- 登录方式：老板手机扫码 + 人脸身份验证（老板本人完成，之后走登录态，不再要密码）
- 上架通道：网页版 https://www.goofish.com/publish（分类自动识别为「AI多模态内容创作」，网页提示该分类建议 APP 发布，实际网页发布成功）
- 商品：60 条可复制提示词 + 3 个案例成片对照…
- 链接：https://www.goofish.com/item?id=1112039440016 (categoryId=50023914)
- 价格：**¥29.90**（议价底线 ¥11.11，不低于底线）
- 主图：docs/commerce/assets/xianyu_prompt_pack_1.jpg（无真人、标「AI 生成 · 虚拟商品」）
- 描述：已含「先看样例 / 虚拟商品交付后不支持无理由退款 / AI 生成 / 禁转售 / 不承诺效果」

## 待接（下一步）

- [ ] 自动回复：网页版没有该入口，需在手机闲鱼 App 里设（话术见上架包「客服三句话」）
- [ ] 第二件 short_video_template（¥59.9 / 底线 ¥28.28）
- [ ] 第三件 deploy_gateway（¥1500 / 底线 ¥384）
- [ ] 咨询转线索：有人问价即 `[[shop:lead add 客户 闲鱼]]`，成交记 `[[shop:ledger add]]`

## 2026-12-24 WSA 装闲鱼 App：装成功，登录页走不通（实测）

- 安装路径：WSA(Android 15) → 华为应用市场 `com.huawei.appmarket` → 闲鱼 `com.taobao.idlefish` 127.8 MB，安装完成并起 `maincontainer.activity.MainActivity`，首页推荐流可加载。
- adb：`adb connect 127.0.0.1:58526` 状态 `device`；`uiautomator dump` 报 `ERROR: null root node returned by UiTestAutomationBridge`，拿不到控件树，只能坐标盲点。
- 登录入口：`com.taobao.fleamarket.user.activity.login.LoginActivity` → 实际起 `com.taobao.idlefish.custom.FishUserLoginActivity`。
- 两个硬阻塞：
  1) 登录页窗口 `fl=... SECURE ...`（FLAG_SECURE），`screencap` 永久只出 10 KB 纯黑图，无法看界面、无法核对控件。
  2) 该窗口 `Frames: frame=[0,1080][1920,1080]`，**高度为 0**，实际不可见；点击穿透回桌面（焦点跳到 `com.microsoft.windows.homeapp`）。改 `wm size 1080x1920 + density 420` 后闲鱼被挤成右侧 372px 宽的窄条，仍无法正常登录。
- 结论：WSA 上「手机号验证码登录」不可行，属环境渲染限制，非账号问题。已 `wm size reset` / `wm density reset` 还原。
- 可行替代：网页版 goofish.com（Edge 已有登录态，item 1112039440016 即由此发出）继续上架与消息；App 端自动回复需本人在自己手机上的闲鱼 App 内完成登录。
