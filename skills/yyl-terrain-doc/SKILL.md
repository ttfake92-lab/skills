---
name: yyl-terrain-doc
description: 地理历史科普片（地形沙盘纪录片）全流程：一份脚本 → 一条 16:9 横屏、字幕烧入的科普成片。画面主体是浏览器逐帧渲染的真实三维地形（AWS 公开高程数据 + three.js），可在同一机位下切换写实沙盘 / 青绿绢本古地图 / 兵棋标注，支持「抹平山脉」「寒潮南下」「重点区域高亮」等地理演示，每 20–30 秒穿插实拍或 AI 实景镜头；旁白用 Breeze 配音，素材用 Pexels 免费实拍与 TikHub 搜索，混音到 -14 LUFS。范例是《如果没有秦岭》（3 分 56 秒，30 镜）。Use when 用户要做「如果没有 X」「地理决定历史」「三维地形图讲历史/气候/战争」「为什么 X 在这里」这类地理、历史、军事、气候科普视频，或说「像《如果没有秦岭》那样做」，或 /yyl-terrain-doc。不用于纯口播、Vlog、MV、品牌快剪。
---

# yyl-terrain-doc：地形沙盘科普片

**一句话**：全片只有一块真实地形，摄像机在上面平稳地飞；地名、箭头、棋子、字幕全由代码画（零错字）；地形看久了会困，所以每 20–30 秒插一条真实细节镜头。

## 0. 开工前（每次都做）

```bash
python3 <skill>/scripts/doctor.py        # Node 22+、ffmpeg、Chrome、Key 是否就绪
```

- 缺 Key → 让用户**在自己的终端**运行 `python3 <skill>/scripts/setup.py`（会提示去哪里申请、输入时不回显、自动测连通并试选声线）。你只能用 `setup.py --check / --voice <id> / --import-env <文件>`，**不要让用户把 Key 贴进对话**，不要把 Key 写进任何项目文件。
- 必填：`BREEZE_API_KEY`（配音）、`BREEZE_VOICE_ID`、`TIKHUB_API_KEY`（素材搜索）。可选：`PEXELS_API_KEY`（免费可商用实拍，强烈推荐）。
- `<skill>` 指本 Skill 所在目录（含 SKILL.md 的文件夹）。

## 1. 流程与审核门

```
脚本 → 拆旁白 → 三张视觉方案样帧【门 1】→ 路线图 ROADMAP【门 2】→ 声线试听【门 3】
→ 地形镜头 + 实景插入 + 音效配乐 → 半尺寸草稿 + 联系表 + 冷启动理解测试 → 给用户看
→ 修改轮（通常 2 轮，意见原文存 notes/）→ 全尺寸定稿 + 片尾署名
```

| 步骤 | 做什么 | 细节 |
|---|---|---|
| 开片 | `python3 <skill>/scripts/new_film.py <片子文件夹> --title "<片名>"`，之后所有命令都在这个文件夹里跑 `python3 tools/…` | [workflow.md §1](references/workflow.md) |
| 地形 | `tools/build_dem.py --bbox 西,南,东,北 --zoom 7 --name dem`（大底图），主角山脉再来一张 `--zoom 9 --name dem9` | [engine.md §1](references/engine.md) |
| 旁白 | 脚本拆成 `audio/vo-lines.json`（一句一条，**不改用户的字**）；`tts.py audition` 试听 2–3 个声线 → 用户选 → `tts.py run` → `voice_treat.py apply … --medium clean --space room` → `tts.py timing` | [sound.md §1](references/sound.md) |
| 视觉方案【门 1】 | 写 `design/region.js`，用 3 个机位各渲一张样帧：A 写实沙盘、B 青绿绢本、C 兵棋标注（或你更好的方案），问用户选哪种/怎么混 | [workflow.md §2](references/workflow.md) |
| 路线图【门 2】 | `ROADMAP.md`：每镜一行（时间、对应旁白、画面、镜头运动、叠加层、音效），标出哪些是实景插入 | [workflow.md §3](references/workflow.md) |
| 镜头 | 全写在 `design/film.js`（唯一事实源）：`shots` 地形镜头 + `inserts` 实景插入 | [engine.md](references/engine.md)，范例 `examples/qinling/film.html` |
| 实景 | Pexels 优先（免费可商用）；TikHub 只找参考，发布用需用户本人决定；用户自己的素材或 AI 生成也行。`tools/footage.py <clip> --id I01` 拆帧 | [footage.md](references/footage.md) |
| 声音 | `design/sound.json`：画面事件音效点、天气底噪、配乐（旁白时自动压低）→ `tools/build_mix.py` → `audio/master-v1.wav`（-14 LUFS） | [sound.md](references/sound.md) |
| 草稿 | `node tools/capture.mjs --url engine/film.html --video renders/picture-v1.mp4 --params "w=960&h=540" --crf 20`，再 `master_audio.py … --video` 合声音；`tools/sheet.py` 出联系表 | [workflow.md §5](references/workflow.md) |
| 定稿 | 去掉 `--params` 全尺寸重渲（`--crf 17 --maxrate 10M`），片尾署名（地形数据、配音、音乐、素材、字体） | [workflow.md §7](references/workflow.md) |

门 1–3 之后，一直做到草稿再给用户看（除非用户要求中途看）。

## 2. 画面铁律（用户实测反馈，违反就返工）

1. **镜头不晃**：只用缓入缓出的平推、平移、升降；不环绕、不过冲、不手持抖动。电脑上的「动感」到手机上就是晕。
2. **上北下南**：摄像机放在目标南边往北看。寒潮、北方骑兵必须从画面**上方**压下来。
3. **重点区域要高亮**：普通观众不知道四川盆地在哪。主角区域用 `fx.hl`（金色描边 + 提亮）+ 大字标签指给他看。
4. **每 20–30 秒插一条真实细节**：森林、雨打叶子、一边云海一边晴天、火锅、关楼……全是地形会让人昏昏欲睡（用户原话：「像高中地理课本」）。
5. **关键地名用大字**：重要关口、城市一闪而过的小字等于没有。用 `bigTitle()` 或 100 px 以上的字。
6. **字永远代码画**：AI / 实拍画面里不要出现文字；地名、标题、数字、字幕全由引擎叠加。
7. **AI 实景不露人脸**：士兵、骑兵、百姓写远景、背影、剪影。
8. **数字要真**：海拔、长度、年份写进 `research/facts.md` 并注明来源；拿不准的不上屏。

## 3. 冷启动理解测试（每版草稿给用户前做）

开一个全新的子代理（不给它任何上下文），只给它：旁白全文 + 联系表图片。让它写「这片子讲了什么、每段在说什么、哪里没看懂」。它没看懂的地方（地名被挡、箭头方向和旁白对不上、高亮不明显）先改掉再交。《如果没有秦岭》跑了 8 次。

## 4. 生成平台（可选，未预配置）

本 Skill 只预配 Breeze 和 TikHub。AI 实景镜头（Seedance / 可灵 / 即梦 / LibTV 等）由用户自己的平台出：你按 [footage.md §3](references/footage.md) 写好提示词清单（含通用后缀、不露脸、无文字），**列出条数和预估费用，用户同意后**用他已有的工具生成，或让他自己生成后把文件给你。用户说不用 AI 就全用 Pexels / 自己的素材。

## 5. 文件地图

```
SKILL.md                 本文件
README.md                给人看的安装与配置说明
scripts/                 setup.py · doctor.py · keys.py · new_film.py · build_dem.py · tts.py · footage.py
                         build_mix.py · sheet.py · tikhub.py · stock_media.py
                         capture.mjs · mix.py · master_audio.py · voice_treat.py（来自 cinecode，MIT）
starter/                 通用引擎 engine/film.html + design/ 模板（24 秒秦岭小样，能直接渲）
references/              workflow.md · engine.md · sound.md · footage.md
examples/qinling/        《如果没有秦岭》原始引擎、路线图、旁白、AI 实景提示词、两轮修改意见、用户发过的原话、样帧
```

`examples/qinling/film.html` 是定稿用的原始单文件引擎（30 个镜头、寒潮流线、兵棋、剖面卡、实景插入全套写法），写新片子的叠加层时先去那里找现成写法（搜 `OV.` 和 `INS`）。它的地理参数是写死的，新片子用 `starter/` 的参数化引擎。
