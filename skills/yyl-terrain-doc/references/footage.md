# 实景镜头：从哪来、怎么用

为什么要实景：地形是主角，但全是地形会困（用户第一轮最大的意见）。每 20–30 秒插一条 3–5 秒的真实细节：地方生活（火锅、茶馆、稻田）、气候现象（暴风雪、云海压在山脊、雨打叶子）、关键地点（关楼、古栈道、城墙）、历史场面（远景骑兵、行军背影）。

优先级：**Pexels 免费实拍 → 用户自己的素材 → AI 生成（用户同意）→ TikHub（只做参考，发布用需用户本人决定）**。

## §1 Pexels / Pixabay / Unsplash（免费可商用，首选）

```bash
python3 tools/stock_media.py search --type video --provider pexels --query "Chongqing aerial" \
        --orientation landscape --per-page 15 --json-out research/stock/chongqing.json
```

- 英文搜效果好；中国地名 Pexels 有不少（成都、重庆、西安城墙、三峡、熊猫、峨眉山、稻田、油菜花），冷门古迹（剑门关）基本没有。
- 结果里先看 `previewUrl`（封面图），挑中再下载：

```bash
python3 tools/stock_media.py download --search-file research/stock/chongqing.json --index 3 \
        --out research/stock/S2.mp4 --manifest research/stock/manifest.json
python3 tools/footage.py research/stock/S2.mp4 --id S2 --start 1 --seconds 5
```

- `LICENSES.csv` 记：文件、来源页、作者、Pexels License、改动（裁切 16:9、调色）。Pexels 不强制署名，片尾写「部分素材来自 Pexels」更好。

## §2 TikHub（抖音 / 小红书 / YouTube / X 搜索）

```bash
python3 tools/tikhub.py account                                          # 连通 + 余额
python3 tools/tikhub.py search --platform douyin --query "剑门关 航拍" --sort popular --limit 20 --json-out research/tk/jmg.json
python3 tools/tikhub.py download --search-file research/tk/jmg.json --index 0 --out research/tk/jmg-0.mp4
```

- 用途：找参考画面和机位思路（这地方真实长什么样、季节、光线），写 AI 提示词或给用户看。每次搜索扣少量 TikHub 余额。
- ⚠️ 版权：这些是平台用户上传的作品，版权属于作者。**直接剪进要发布的成片有侵权风险**：必须告诉用户，由用户本人决定，并在 README / LICENSES.csv 记来源。能用 Pexels 或 AI 覆盖的就别用。
- 平台列表与参数：`python3 tools/tikhub.py platforms`、`python3 tools/tikhub.py search -h`。

## §3 AI 实景（用户自己的生成平台）

Skill 不预配 AI 平台。需要时：

1. 写提示词清单 `research/ai-shots.json`（格式同 `examples/qinling/ai-shot-prompts.json`）：每条 `{id, prompt}` + 一段通用后缀。
2. 给用户一张表：编号、画面、时长（3–5 秒就够）、条数、预估费用。**用户同意后**再用他已有的工具（Seedance、可灵、即梦、LibTV、Runway…）生成，或请他自己生成后把文件给你。
3. 下载的原片放 `research/ai/`，`footage.py` 拆帧，`LICENSES.csv` 记「AI generated（平台 模型）」。

提示词写法（范例 19 条全部可用）：
- 一句话说清**这是什么地方、什么季节、什么天气、看到什么**，镜头运动只写「缓慢平移 / 缓慢推近」。
- 通用后缀（每条都加）：`真实纪录片航拍质感，画面稳定，镜头平稳缓慢移动，无晃动，无抖动，自然光，细节丰富，无字幕，无文字，无水印。`
- 方向要和地图一致：「山脊北侧（画面上方）被雪云堆满，南侧（画面下方）晴空」。
- 人物一律远景、背影、剪影，不露脸；不写真实人名、品牌。
- 16:9、720p、5 秒、无背景音乐（声音由混音负责）。

## §4 用户自己的素材

用户给的实拍（航拍、旅行素材）直接 `footage.py` 拆帧使用；竖屏素材裁 16:9 会丢很多，先问用户。
