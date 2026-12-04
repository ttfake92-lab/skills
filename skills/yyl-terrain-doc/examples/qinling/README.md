# 范例：《如果没有秦岭》

3 分 56 秒 · 1920×1080 · 30 fps · 30 个地形镜头 + 19 条 AI 实景 + 4 条 Pexels 实拍 · 约 60 个音效点。两天做完，用户一共只发了 4 段话。

| 文件 | 内容 |
|---|---|
| `script.md` | 用户写的原始脚本 |
| `user-prompts.md` | 用户在整个过程里发过的原话和点选（照这个节奏协作） |
| `making-of.md` | 完整制作过程、成本、踩坑 |
| `ROADMAP.md` | 路线图（视觉系统 + 30 镜分镜表）——写新片子的路线图照这个格式 |
| `notes-round-1.md` / `notes-round-2.md` | 两轮修改意见原文（画面铁律就是从这里来的） |
| `film.html` | 定稿用的原始单文件引擎：所有镜头、叠加层、实景插入。**找写法来这里抄**（搜 `OV.`、`coldStreams`、`INS`） |
| `vo.js` / `vo-lines.json` | 23 句旁白和时间 |
| `build_mix.py` | 原始混音脚本：60 个音效点的时间和事件 |
| `ai-shot-prompts.json` | 19 条 AI 实景提示词 + 通用后缀 |
| `style-frames/` | 三张视觉方案样帧（A 写实沙盘 / B 青绿绢本 / C 兵棋）和一张定稿联系表 |

注意：当时的配音是 Fish Audio、配乐是 Epidemic Sound、AI 实景是即梦 Seedance 2.0 Fast；本 Skill 默认改用 Breeze 配音，配乐与 AI 平台由使用者自选。
`film.html` 的地理参数是写死在代码里的；新片子请用 `starter/` 的参数化引擎（`design/region.js` + `design/film.js`）。
