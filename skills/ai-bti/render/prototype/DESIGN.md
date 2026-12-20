# AI-BTI 视觉方案 v4：「走进另一个场域」

- **正式版：`render/story.html`**（12 个空间、16 页，按样例数据共 49 拍；完全由 `out/story.json` 驱动）
- 评审样张：`render/prototype/dive.html`（8 个空间，31 拍）。v4 评审通过后并进了正式版。
- 上一版正式页面（翻页 + 霞鹜文楷 + 松鼠）存档在 `render/legacy/story-v1.html`。
- 旧版本都保留着，方便对照：
  - `dive-v3.html`：代码画的电路板。太具象，像功能演示，已放弃。
  - `dive-v2.html`：热成像照片，有那栋只剩一扇窗亮着的大楼。
  - `scroll.html`：衬线体，连续滚动。

## 1. 概念

不再画电脑里的零件。我们把电脑抽象成一组**空间**：一扇门、一座大厅、一栋楼、一片荒原、一条走廊。往上滑，就是用一台热成像相机穿过一扇扇门，走进另一个场域。

这一版延续了 v2 那栋楼的思路：**画面本身很安静，变化的只有温度**。灯一盏一盏灭掉，只剩你那一扇还亮着。哪里烫、哪里冷，都由你这一年的数据决定。

右上角一直显示当前的「路径」，右侧是深度计。路径是唯一保留的电脑元素，用来提醒用户：这些空间其实就是你硬盘里的那些文件夹。

正式版的页序由 `compose.py` 决定（骨架页 + 按惊喜分挑出的页，见 `references/surprises.md`），每页一个空间。下表是最初的固定阵容：

| 深度 | 页 | 空间 | 路径 | 温度怎么讲数据 | 拍数 |
|---|---|---|---|---|---|
| 00 | 入口 | 屏幕前 → 门 | `~/` → `/dev/you` | 封面里笔记本的屏幕上出现一扇发光的门。第一下滑动，屏幕张开铺满视野，你站到了门前。 | 2 |
| 01 | `first_met` | 门 | agent 的会话目录 | 你对 AI 说的第一句话逐字打出来，门里的光随之变强，最后落在「N 天」。 | 3 |
| 02 | `reread` | 记忆大厅 | `~/**/*.jsonl` | 两侧墙由成千上万个格子组成。token 总数出现时整座大厅亮起，接着按 cache 占比一格格熄灭，最后只剩 4 格还烫着。 | 3 |
| 03 | `receipt` | 账房 | `/usr/local/bill` | 一道白热的光柱从天花板落下。账单数字往上涨，收据打出来，盖章时地上的光池闪一下。 | 3 |
| 04 | `power` | 反应堆 | `/sys/power/estimate` | 核心随电量估算烧热，最后一拍在估算区间里闪烁；四个换算逐行数上去，小字是区间。 | 3 |
| 05 | `night` | 夜楼 | `/var/log/night` | 时钟从 21:00 走到你最晚的那一刻：「灯一盏一盏灭了。」→「大部分人已经睡了。」→「整栋楼，只剩你这一扇还亮着。」 | 4 |
| 06 | `trio` | 三扇门 | `~/records` | 先看全景，再一扇扇走近，每扇门后一个纪录，最后退回来三扇全亮。 | 卡数 + 2 |
| 07 | `meltdown` | 裂墙 | `/var/log/mood` | 裂缝的温度就是破防指数：佛系时偏冷，破防时白热。 | 3 |
| 08 | `duel` | 对坐 | `~/.history/you-vs-ai` | 两把椅子的温度按「你说得对」的次数，赢的一方一直亮着。 | 3 |
| 09 | `wall` | 画廊 | `~/projects/**/final.*` | 作品图依次挂上墙，点一下藏起。 | 2 |
| 10 | `top_project` | 荒原 | `~/projects` | 5 座塔对应 5 个项目，亮度按 token 取对数。镜头走向最高的那座，作品扇形展开。 | 2 |
| 11 | `graveyard` | 荒原（冷宫） | `~/projects/.trash` | 镜头逐座走过冷掉的塔，旁边是它的遗言。 | 墓数 + 1 |
| 12 | `dig` | 荒原 | `~/projects` | 退回全景：填上了的塔还烫，坑都冷了。 | 1 |
| 13 | `nag` | 回廊 | `~/projects/<项目>/.history` | 每说一次「继续」，就有一道热脉冲沿走廊送到尽头，尽头更烫一点，镜头也往里推一步。气泡上是真实时间。AI 回「好的，我继续。」之后热度退下去。 | 次数（最多 5）+ 1 |
| 14 | `reveal` | 核心 | `/dev/core` | 四根柱子对应四个人格字母。每锁定一个字母，就烧亮一根柱子。 | 5 |
| 15 | `summary` | 出口 | `~/ai-annual-report-card.png` | 拉远，四根柱子都亮着，分享卡叠在上面。 | 1 |

`compose.py --extra` 加回的备选页没有专属场景，会套 `K.generic`，放进一个相近的空间（如 `calendar` → 夜楼，`marathon` → 回廊）。

## 2. 画面做法：AI 画空间，代码管温度

**空间由 AI 生成**：
- 每个空间是一张即梦 5.0 生成的白热灰度热成像图，9:16，1440×2560，放在 `assets/gen/realm/`。
- 这些图只当作**温度图**用，不直接显示原色。

**温度由代码管理**：
- 一个 WebGL shader 把灰度换算成热成像色阶，再叠上柔和的等高线色带、暗角和胶片颗粒。所以 12 张图的色调完全统一。
- 数据通过每张图的「热状态」改写温度：

| 参数 | 作用 | 用在哪里 |
|---|---|---|
| `gain` / `gamma` | 整体亮度和对比 | 大厅亮起、门越来越亮 |
| `night` + `grid` | 按格子网格随机熄灭一部分格子，熄灭的格子降到 `off`（约 0.3），不会完全变黑，空间结构仍然看得见 | 大楼的窗、大厅的格子 |
| `keep` | 这些位置保持原温度，不受熄灭影响 | 你那扇窗、门、4 个仍然烫的格子 |
| `cool` | `keep` 以外的区域整体降温 | 荒原上的冷塔、回廊 |
| `spots` | 额外加热的点或竖条，`r` 写成 `n.rr` 时表示竖向拉伸 n 倍 | 光柱、热脉冲、柱子烧亮 |

- **文字区避让**：每一帧都实测当前文字块的位置，文字下方的温度压到一半，所以文字永远落在暗处，读得清楚。
- 每一幕的 `cam(p)`、`heat(p)`、`render(p)` 都是只依赖节拍进度 p 的纯函数。导出视频时逐帧采样，结果是确定的。
- 导出模式下页面里的 CSS 过渡全部关掉，淡入淡出改由时间线算出（`VT`），所以每一帧都和现场看到的一样，又不依赖截图速度。

## 3. 转场：穿门而过

- **换空间**：镜头对准当前空间的「门」（门洞、窗、走廊尽头、塔身），一口气推进约 7 倍。当前空间同时暗下去。下一个空间从这个点里以 0.12 倍大小长出来，并以圆形向外扩散展开。往回滑时整个过程倒放。
- **同一空间内**（例如 00 → 01）：只移动镜头、只变温度，不换图。
- **开场**：封面照片上的笔记本屏幕是一个裁切窗口，门的图像贴在屏幕的透视四边形里。第一次滑动时窗口张开，铺满整个视野。

## 4. 交互：每一次滑动都落在一个完整的节点上

v3 已经验证过这套交互，这一版沿用：
- 不用原生的连续滚动。每一幕事先定好若干**节拍**，一次手势只走一拍，并且会把这一拍的变化**完整播放完**：
  - 幕内约 1.0 秒
  - 换空间约 1.6 秒
  - 开场约 1.9 秒
- **鼠标滚轮 / 触控板**：间隔小于 220ms 的一串滚轮事件算一个手势，最多走一拍。触控板的惯性尾巴会被吞掉。
- **手机**：上滑或下滑超过 36px 算一拍，轻点也算下一拍。
- **键盘**：↓、空格、回车前进，↑ 后退。往回走会倒着播放。

## 5. 版式：一套网格，严格对齐

- 所有文字和图像都对齐左边线 `--L`；右边线 `--R` 给深度计留出位置。
- 竖屏：画面铺满整屏，文字放在上下两个区块。
- 横屏：文字在左栏；画面占右侧 60%，左边缘有 130px 的羽化。
- 画面上的标注都由图像坐标换算到屏幕坐标得出，再夹进网格以内：
  - 塔的编号浮在塔顶上方
  - 气泡指向你那扇窗
  - 字母落在柱子上，宽度按柱宽算
- 对话气泡统一高 40px、间距 10px，只做位移和淡入。

## 6. 视觉语言

- **只用无衬线字体**：
  - 字标和数字：`Avenir Next Condensed` 粗斜体，加 `skewX(-6deg) scaleX(.9)`。
  - 中文标题：苹方中粗，加 `skewX(-10deg) scaleX(.86)`。
  - 正文用苹方，标签用等宽字体。
  - 正式版暂时只用系统字体栈（Mac 上效果最好）。要在其他系统上保持一致，可以打包开源字体子集：拉丁字用 Barlow Condensed，中文用思源黑体 Heavy。下载字体前先问用户。
  - 中文标题按空格和标点断行（`word-break: keep-all` + `text-wrap: balance`），不会把「一起」拆开。
- **热成像色阶**：黑 → 紫 → 蓝 → 青 → 薄荷绿 → 绿 → 黄 → 橙 → 白热。
- **颜色**：
  - 文字：米白
  - 强调色：荧光柠檬绿 `#D9FF4A`
  - 热数字：白热黄
  - 冷掉的东西：冷蓝 `#8C9BFF`

## 7. 素材

`assets/gen/realm/` 里共 12 张灰度 JPG。它们是通用素材，不含任何用户数据，所有用户共用。候选原图在 `assets/gen/raw/v4/`、`raw/v5/`，已被 gitignore。

生成命令：`dreamina text2image --ratio=9:16 --resolution_type=2k --model_version=5.0 --generate_num=2`，选一张后转灰度。

公共后缀 `$S`：
> white-hot grayscale thermal camera image, black is cold and white is hot, soft blurred heat glow, smooth tonal gradients, fine sensor grain, abstract minimal monumental architecture, surreal dreamlike interior space, cinematic, no text, no logos, no people, vertical composition, large empty dark area at the top and at the bottom of the frame

| 文件 | 提示词主体（后接 `$S`） |
|---|---|
| `door.jpg` | an immense dark empty void with a reflective black floor, a single narrow tall doorway standing alone in the far distance at the center, bright white light pouring out of the doorway and spilling across the floor toward the viewer |
| `hall.jpg` | an endless symmetrical hall whose walls are made of countless identical small square cells stacked from floor to ceiling, one-point perspective receding to a distant vanishing point at the center, most cells glowing softly warm |
| `fall.jpg` | a colossal dark concrete chamber, a thin vertical waterfall of white-hot light falling from a small opening high in the ceiling and pooling into a glowing pool on the floor, mist |
| `reactor.jpg` | a vast dark cylindrical chamber with one enormous spherical reactor core suspended at the exact center, thick cables running across the floor toward it, the core glowing white-hot, heat haze |
| `tower.jpg` | a tall residential apartment tower at night seen frontally, a regular grid of hundreds of small windows, most windows warm and lit, dark sky, flat symmetrical facade filling the middle of the frame |
| `arches.jpg` | a long dark monumental wall with three identical tall narrow arched doorways side by side, evenly spaced, seen frontally, symmetrical, a soft glow inside each doorway, polished floor |
| `crack.jpg` | a colossal dark concrete wall filling the frame seen frontally, a single jagged vertical crack running down its middle from top to bottom, hot light seeping through the crack, small rubble on the floor |
| `chairs.jpg` | an empty dark hall seen from the side, two identical tall high-backed chairs facing each other at the far left and far right, symmetrical, a faint glow on the floor between them |
| `gallery.jpg` | a dark art gallery seen frontally, the back wall covered by a regular grid of many identical empty rectangular frames, symmetrical, soft glow inside the frames, polished floor |
| `plain.jpg` | a vast dark plain at night with five tall monolithic slab towers of different heights standing far apart in a loose row, low fog on the ground, brutalist, some towers warm some cold |
| `corridor.jpg` | an infinitely long narrow corridor with identical doors on both sides receding to a vanishing point at the exact center, symmetrical one-point perspective, faint warm glow at the far end |
| `pillars.jpg` | a dark circular sacred hall, four identical tall rectangular stone pillars standing side by side in a row at the center, evenly spaced, seen frontally, faint glow on the floor |

锚点（图像坐标 u, v，0–1）是在画了网格的对照图上量出来的，写在 `story.html` 顶部的常量里。换图时要重新量：

| 空间 | 常量 | 量的是什么 |
|---|---|---|
| door | `DOOR` | 门洞中心 |
| hall | `HALL_VP`、`HALL_HOT` | 灭点；最后还烫着的 4 个格子 |
| fall | `FALL_TOP`、`FALL_POOL` | 光柱顶部；地上光池 |
| reactor | `CORE` | 球心（球体约 u .37–.62，v .46–.61） |
| tower | `ME`、`WIN_GRID` | 你那扇窗；窗格网格的原点和间距 |
| arches | `ARCH` | 三扇门的中心 u（.26 / .5 / .743），门洞 v .48–.72 |
| crack | `CRACK` | 裂缝的 u（约 .51）和中心 |
| chairs | `CHAIR` | 两把椅子的位置和椅背顶 |
| gallery | `GAL` | 画框区中心 |
| plain | `MONO` | 5 座塔的左右边、塔顶和塔底 |
| corridor | `COR_VP` | 走廊尽头 |
| pillars | `PILLARS` | 4 根柱子的中心 u、上下沿和柱宽 |

素材说明：
- 封面 `assets/gen/cover.jpg` 继续使用。
- `board.jpg`、`city.jpg`、`core.jpg` 只被 v2 和 v3 引用，正式版不用。确定不回退后可以删除。
- 旧版用的 `render/mascot.js` 和 `render/fonts/LXGWWenKai-Medium.ttf` 正式版也不再引用。

## 8. 检查结果

正式版用样例数据在两种尺寸上逐拍检查：手机 390×844 和桌面 1440×900，49 拍全部截图。
- 没有 JS 错误，也没有 shader 错误。
- 文字和塔编号、气泡、收据、印章、作品图、椅子上的比分、字母、分享卡、按钮、HUD 之间没有重叠；塔编号之间、作品图之间也没有重叠。
- 所有文字都在 `[L, 屏宽 − R]` 以内。横屏时画面上的标注都在文字栏右边（46vw 以后）。
- 对话气泡的高度（40px）和间距（10px）全部一致。
- 导出：图片 16 张 1080×1920 加分享卡（906×1372），约 14 秒。视频 1080×1920 MP4，138 秒，约 22MB（crf 26；热成像颗粒每帧都在变，crf 19 会到 200MB），在 M 系列 Mac 上渲染约 4 分钟。

## 9. 还可以做的

1. 打包开源字体子集（见第 6 节），让 Windows / Linux 上的样子和 Mac 一致。需要先征得用户同意再下载。
2. 可选：用即梦 `frames2video` 给几个关键转场做真实运镜视频，替代代码缩放。
3. 备选页（`--extra`）现在都用通用场景；哪一页常用，再给它做专属的温度叙事。
