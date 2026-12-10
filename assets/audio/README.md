# 阶段一核心台词音频（可选）

把预生成的音频放在这里，文件名用 `prompt_id`：

- `S1_INTRO_01.mp3`
- `S1_INVITE_01.mp3`
- …

控制器会优先播放本地资产；没有资产时走讯飞在线合成 + 缓存；
没有凭据时只显示字幕，游戏照常。

生成命令（需要讯飞凭据，不在服务器上跑）：

```bash
set -a && . ./.env && set +a
.venv/bin/python tools/render_voice.py
```
