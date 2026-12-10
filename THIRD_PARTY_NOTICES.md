# 第三方组件与许可

## dexterous-hand-rps（网页版猜拳）

- 来源：https://github.com/linker-bot/dexterous-hand-rps
- 上游：https://github.com/soulteary/dexterous-hand-rps
- 使用部分：`5.always-win/`（本地化到 `assets/web_rps/`）
- 许可证：Apache License 2.0，全文见 `assets/web_rps/LICENSE`
- 修改日期：2026-12-10
- 修改内容：
  - 改为本地静态资源，不依赖外网 CDN；
  - 界面改为儿童友好的全屏视频 + 倒计时 + 结果展示；
  - 移除“机械手总赢”的演示逻辑，改为孩子赢/平/机械手赢的温和概率；
  - 机械手接口改为 `POST /api/rps {"pose": "ROCK|PAPER|SCISSORS"}`；
  - 增加 QWebChannel 回合/结束回调，供森林小伙伴主程序使用。
