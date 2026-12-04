# 工作流细节

范例的完整过程见 `examples/qinling/making-of.md`，用户在整条片子里发过的原话见 `examples/qinling/user-prompts.md`（只有 4 段话 + 几次点选，照这个节奏和用户协作）。

## §1 开片

```bash
python3 <skill>/scripts/new_film.py <片子文件夹> --title "如果没有三峡"
cd <片子文件夹>
```

- 片子文件夹放在用户的工作目录里（用户有自己的项目结构就放进去，比如 `projects/<日期-片名>/film/`）。
- 用户给的脚本复制一份到 `research/script.md`。**脚本是用户的，不改字**；发现事实错误，标出来问用户。
- `STATE.md` 记录选择（格式、声线、配乐、视觉方案、AI 用不用），每完成一步勾一项。新会话接手时先读它。

开工时问用户的问题（一次问完，能从脚本推断的不问）：
1. 横屏 16:9 还是竖屏 9:16（默认横屏；竖屏把 `--params "w=1080&h=1920"`，镜头构图要重想）
2. 字幕烧进画面吗（默认烧）
3. 实景镜头：只用免费素材 / 允许 AI 生成（用户自己的平台）/ 用户自己有素材
4. 配乐：用户自己的曲子 / 免费曲库（见 sound.md §3）/ 不要音乐

## §2 视觉方案（门 1）

先定 `design/region.js`（地理，见 engine.md §2），再用同一块地形渲三张样帧给用户挑：

| 方案 | 画面 | 适合讲 |
|---|---|---|
| A 立体地形沙盘 | 写实分层设色，暖阳斜照，空气透视（`fx: {sunWarm, haze}`） | 气候、地貌、今天 |
| B 青绿舆图 | 同一地形洇成青绿山水绢本，竖排宋体地名、朱印（`fx: {paint: 1}`） | 古代历史 |
| C 夜色兵棋 | 压暗 + 箭头、棋子、关口叉、势力范围染色（`fx: {dim, zones}`） | 打仗、割据 |

样帧做法：在 `design/film.js` 里临时放 3 个短镜头，`node tools/capture.mjs --url engine/film.html --out review/looks --frames "45,135,225"`，把 PNG 用文件发给用户。范例的三张在 `examples/qinling/style-frames/`，用户最后选了「A+B+C 混合」：讲气候用 A，一说「当年」就洇成 B，打仗时叠 C。

## §3 路线图（门 2）

`ROADMAP.md` 开头三行：**一句话**（片子证明什么）、**转折**（前后半段的关系）、**结尾回扣开头**。然后是视觉系统（每层什么时候用）、标志性动作（比如「抹平」用两次，第二次更狠），最后是分镜表：

| # | 时间 | 旁白 | 画面与动作 | 机位 |
|---|---|---|---|---|

- 时间以旁白为准：先做旁白和 `tts.py timing`，再填时间。
- 每 20–30 秒至少一条实景插入，在表里标「实景」并写清拍什么。
- 第 1 帧就要动（俯冲、推进），2 秒内出现主角地名或大字，不要黑场开头。
- 范例：`examples/qinling/ROADMAP.md`。

## §4 制作顺序

1. 旁白（sound.md §1）→ `design/vo.js` 有了真实时间。
2. `design/film.js` 从头到尾写地形镜头（engine.md），每写 5–6 镜就抽几帧看：`--frames` 截图，不要等全片。
3. 实景：搜、下、拆帧（footage.md），加进 `inserts`。
4. 音效与配乐（sound.md §2–4）。

## §5 草稿与自检

```bash
node tools/capture.mjs --url engine/film.html --video renders/picture-v1.mp4 --params "w=960&h=540" --crf 20
python3 tools/build_mix.py
python3 tools/master_audio.py audio/master-v1.wav renders/draft-v1.mp4 --video renders/picture-v1.mp4
python3 tools/sheet.py renders/draft-v1.mp4 --every 4 --out review/sheet-v1
```

半尺寸约 10–15 fps（M 系列芯片），4 分钟片子约 10 分钟。长任务用后台运行，加 `--status renders/status.json` 看进度。

交给用户前自己过一遍：
- 联系表里：有没有黑帧、缺实景（引擎会写「缺实景 I05」）、字被挡、地名出画、两镜画面重复。
- 对照「画面铁律」（SKILL.md §2）逐条查：晃不晃、上北下南、重点区域亮不亮、实景间隔、大字。
- 冷启动理解测试（SKILL.md §3）。
- 声音：`review/sound-audit.md` 每个画面事件都有声音或理由；成片 -14 LUFS。

把草稿视频用文件发给用户，附一句「看的时候带时间码提意见，比如 1:41 闪了一下」。

## §6 修改轮

- 用户意见原文存 `notes/round-N.md`，逐条改，改完在 STATE.md 记一行。
- 意见里讲了原因（「上北下南」「普通观众看不出」）的，**举一反三**把同类镜头一起改。
- 删一句旁白：直接裁 `audio/vo/VOxx.wav` 或改 vo-lines 重合成，再 `tts.py timing`，后面所有镜头时间跟着挪（film.js 里的时间最好写成相对旁白的，例如 `VO.find(v=>v.id==='VO05').t`）。
- 范例两轮意见：`examples/qinling/notes-round-1.md`、`notes-round-2.md`。

## §7 定稿

```bash
node tools/capture.mjs --url engine/film.html --video renders/picture-final.mp4 --format png --crf 17 --maxrate 10M
python3 tools/master_audio.py audio/master-v<N>.wav renders/<片名>.mp4 --video renders/picture-final.mp4
```

- 片尾署名（最后一镜的 `ov` 里画两行小字）：地形数据 Mapzen / AWS Terrain Tiles（SRTM · GMTED · ETOPO1）· 配音 Breeze · 音乐 <曲名/来源> · 实拍 Pexels · AI 实景 <平台> · 字体 Noto Serif SC / Noto Sans SC / Ma Shan Zheng。
- `LICENSES.csv` 每样外部素材一行（文件、类型、来源链接、作者、许可、改动）。
- 全尺寸 4 分钟约 20–25 分钟渲染。
