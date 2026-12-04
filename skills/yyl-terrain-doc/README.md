# yyl-terrain-doc · 地形沙盘科普片 Skill

把一份脚本做成《如果没有秦岭》那样的地理历史科普片：真实三维地形 + 青绿古地图 + 兵棋标注 + 实景穿插 + AI 配音，16:9 横屏，字幕烧入。
适用于 Claude Code（也可在 Codex 等支持 Skill 的工具里用）。

## 1. 安装

把整个 `yyl-terrain-doc` 文件夹放到下面任一位置：

- 所有项目可用：`~/.claude/skills/yyl-terrain-doc/`
- 只在某个项目里用：`<项目>/.claude/skills/yyl-terrain-doc/`

```bash
mkdir -p ~/.claude/skills && unzip yyl-terrain-doc.zip -d ~/.claude/skills/
```

重开 Claude Code，输入 `/yyl-terrain-doc` 或直接说「帮我用这份脚本做一条像《如果没有秦岭》那样的视频」。

## 2. 电脑需要

| 软件 | 说明 |
|---|---|
| Python 3.9+ | 只用标准库，不用 pip 装任何东西 |
| Node.js 22+ | 逐帧渲染用（https://nodejs.org） |
| ffmpeg | mac：`brew install ffmpeg`；Windows：https://www.gyan.dev/ffmpeg/builds/ |
| Google Chrome | 无头模式渲染画面；其它路径设 `CHROME_PATH` |
| 网络 | 下载地形数据、three.js、字体、调用 API |

## 3. 配置 API（只需一次）

在**你自己的终端**里运行（输入时不显示，Key 只存在你电脑的 `~/.config/yyl-terrain-doc/.env`，权限 600）：

```bash
python3 ~/.claude/skills/yyl-terrain-doc/scripts/setup.py
```

向导会依次要：

| Key | 必填 | 去哪拿 | 用途 |
|---|---|---|---|
| `BREEZE_API_KEY` | ✅ | https://breeze.blue → 控制台 → API Keys | 旁白配音（中文声线很多，向导里可以搜、选默认声线） |
| `TIKHUB_API_KEY` | ✅ | https://user.tikhub.io → API Token | 搜抖音 / 小红书 / YouTube 参考素材 |
| `PEXELS_API_KEY` | 推荐 | https://www.pexels.com/api/ （免费） | 免费可商用实拍素材 |

检查是否就绪：

```bash
python3 ~/.claude/skills/yyl-terrain-doc/scripts/doctor.py
```

已经有 `.env` 文件的，可以直接导入：`setup.py --import-env /path/to/.env`（只拷认得的 Key，不打印）。
**不要把 Key 贴进对话框，也不要放进 Skill 文件夹再分享给别人。**

## 4. 不需要配置的

- 地形数据：AWS Terrain Tiles，公开免费。
- AI 视频生成（Seedance / 可灵 / 即梦等）：Skill 不预配，需要时 AI 会给你提示词清单和费用，你同意后用你自己的平台生成。
- 配乐和音效：用你自己的曲库，或 Pixabay / Freesound 免费素材。

## 5. 做一条片子大概是这样

1. 把脚本给 AI，告诉它配音风格和用不用 AI 实景。
2. AI 出三张视觉方案样帧（写实沙盘 / 青绿古地图 / 兵棋），你选。
3. AI 写路线图（每个镜头画什么），你确认；试听 2–3 个声线，你选。
4. AI 做完整版半尺寸草稿给你看。你带时间码提意见（「1:41 闪了一下」「寒潮应该从上方来」）。
5. 一般两轮修改后出 1080p 定稿。

范例《如果没有秦岭》的全部提示词、两轮修改意见、源码在 `examples/qinling/`。

## 6. 致谢与许可

- 渲染与混音工具 `capture.mjs`、`mix.py`、`master_audio.py`、`voice_treat.py` 来自 cinecode（https://github.com/sarpstar/cinecode ，MIT，见 `LICENSE-cinecode-MIT.txt`）。
- 地形：Mapzen / AWS Terrain Tiles（SRTM、GMTED、ETOPO1 等）。字体：Noto Serif SC、Noto Sans SC、Ma Shan Zheng（SIL OFL，开片时自动下载）。
