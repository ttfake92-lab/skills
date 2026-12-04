# 地形引擎

`engine/film.html` 是通用引擎，一般不改。每条片子只写两份文件：`design/region.js`（地理）和 `design/film.js`（镜头）。旁白时间 `design/vo.js` 由 `tts.py timing` 生成。

预览：在片子文件夹里 `python3 -m http.server 8000`，浏览器开 `http://localhost:8000/engine/film.html?w=960&h=540&t=45`（`t=` 停在第几秒）。截图检查用 `capture.mjs --frames`（更可靠）。

## §1 高程数据

```bash
python3 tools/build_dem.py --place 秦岭                                  # 常见地名的建议范围
python3 tools/build_dem.py --bbox 97,24,117,40 --zoom 7 --name dem       # 底图：故事涉及的全部范围再往外扩 2–3°
python3 tools/build_dem.py --bbox 103,31.5,112,35 --zoom 9 --name dem9 --size 768   # 主角细部：镜头贴近时用
```

- 数据：AWS Terrain Tiles（Mapzen terrarium），免费、无 Key，瓦片缓存在 `research/dem/tiles/`。
- 底图别太大：z7 一块瓦片约 2.8°，超过 10×10 块就降到 z6。细部区域在底图里面，镜头 `mesh: 'fine'` 时显示。
- 海面高程 < 1 m 画成深蓝。

## §2 region.js

| 字段 | 含义 | 怎么定 |
|---|---|---|
| `origin` | 投影原点 [经, 纬] | 主角区域中心 |
| `span` | 100 个场景单位 = 多少度经度 | ≈ 底图宽度（度）。镜头高度 `h` 用同一单位：大全景 50–90，区域 15–35，贴近山脊 6–15，低飞 2–4 |
| `dems` | 高程图名字 | `['dem', 'dem9']` 或只有 `['dem']` |
| `exag` | 高度放大 | 大范围 6–12（不放大山是平的），小范围 2–4 |
| `flatten` | 「抹平」区 `{lon:[西,东], lat:[南,北], soft}` | 主角山脉外接框，soft 是边缘过渡（度） |
| `ridge` | 山脊高亮线段 `{a, b, band, minElev}` | a→b 沿主脊走向，band 是带宽（度） |
| `frost` | `{lat}` 以北结霜 | 冷暖分界的纬度 |
| `highlight` | 重点区域椭圆 `{center, radius:[经向, 纬向], maxElev}` | 盆地/平原/海峡；maxElev 以上不染色（让周围山保持原色） |
| `zones` | 最多 4 个势力椭圆 `{center, radius, tint:[r,g,b]}` | 三国、割据；tint >1 加强、<1 减弱该通道 |
| `paintCenter` | 青绿绢本从哪里洇开 | 主角山脉中段 |

## §3 film.js

```js
export default function film(K) {
  const { W, H, S, P, text, label, pin, route, token, cross, seal, tag, bigTitle, ease, eo, win, rng, lerp, proj } = K;
  const shots = [ { t0, t1, name, from: P(经, 纬, 高), to: P(经, 纬, 高), at0: [经, 纬], at1: [经, 纬], fov, mesh, fx, ov }, … ];
  const inserts = [ { id: 'I01', t0, t1, nf, skip, push, ov: u => tag('成都', '火锅', u) }, … ];
  return { title, duration, shots, inserts, subMax: 18, subtitles: true, always: t => {} };
}
```

### 镜头
- `from → to` 摄像机路径，`at0 → at1` 看向哪里，缓入缓出（esine），**不要**加抖动、环绕、过冲。
- **上北下南**：摄像机纬度 < 目标纬度（在南边往北看），经度大致相同。侧看山脊剖面（东边看西）只在专门讲「剖面」时用。
- 镜头之间没有空隙：一镜的 `t1` = 下一镜的 `t0`；实景插入覆盖的时间段里地形镜头不渲染（但仍要有一个镜头占位）。
- 相邻两镜的机位要么连续（上一镜的 `to` = 下一镜的 `from`，像一镜到底），要么明显不同（硬切）。差一点点的跳切最难看。
- `fov` 30–40；`mesh: 'fine'` 用细部高程（贴近主角山脉时）。

### fx：地形效果（u = 镜头内进度 0→1）
| 键 | 效果 | 典型写法 |
|---|---|---|
| `hl` | 重点区域金色描边 + 提亮 + 呼吸 | `hl: ease((u-.3)/.3)` |
| `flat` | 抹平 flatten 区的山 | `flat: ease(u/.5)`；还原 `1-ease((u-.6)/.3)` |
| `ridge` | 山脊金色带 | `ridge: .6` |
| `frost` / `summer` / `desert` | 结霜 / 夏季更绿 / 荒漠化 | 「如果没有山」：`desert: ease((u-.2)/.5)` |
| `glow` | 重点区域暖光（富庶、灯火） | `glow: .8` |
| `paint` | 洇成青绿绢本（古代） | `paint: ease(u/.5), paintC: [经, 纬]`；回到现代 `1-ease(u/.45)` |
| `zones` | 势力染色 | `zones: [1, 1, 1, 0]` |
| `haze` / `dim` / `sunWarm` | 空气透视 / 压暗 / 暖色低角度阳光 | 大全景 `haze: .004`，贴近 `.012` |

`paint > .5` 时引擎自动切换「墨字」：`pin` 变竖排宋体，`token` 变朱红描边，字幕变墨色。

### ov：叠加层工具（全部代码画）
| 工具 | 用途 |
|---|---|
| `text(str, x, y, {size, font:'Serif'/'Sans'/'Brush', weight, color, alpha, letter, shadow, blur, halo, align})` | 任意字；size 按 1920 宽写，引擎自动缩放 |
| `label(str, 经, 纬, {...})` | 贴在地面上的大地名（默认金色宋体，重点区域用） |
| `pin(名, 经, 纬, alpha, 副标题)` | 城市针 |
| `route(点列, 进度, {color, w, dash, glow})` | 逐渐画出的箭头路线（进军、寒潮、古道） |
| `token(字, 经, 纬, 颜色, alpha, {pop, size})` | 兵棋棋子 |
| `cross(经, 纬, alpha, 名)` | 关口/被灭的叉 |
| `seal('四字印文', x, y, alpha)` | 朱印 |
| `tag(主, 副, u)` | 实景左上角地名条 |
| `bigTitle(大字, 副标题, u)` | 整屏毛笔大标题（剑门关这种关键地点） |
| `proj(经, 纬, lift)` → `[x, y, z]` | 地理坐标转屏幕坐标（z>1 在镜头后面，不要画） |
| `ease` `eo` `win(u, 起, 止, 渐变)` `rng(seed)` | 动画曲线、出现窗口、确定性随机数（禁止 Math.random，每帧必须可复现） |

更复杂的写法去 `examples/qinling/film.html` 抄：寒潮流线 `coldStreams`、季风雨带 `OV.monsoon`、沙尘 `OV.desert`、六国打叉 `OV.qin2`、古道锁死 `OV.gates`、山脊剖面卡 `OV.card`、成都灯火 `OV.chengdu`。那份文件用的是旧坐标写法（`X(lon)`、`OV[名字]`），搬过来时改成 `K.proj` 和镜头里的 `ov`。

### 实景插入
`footage.py` 拆好帧后加一行。`nf` = 帧数，`skip` 跳过开头几帧（AI 视频开头常有一两帧不稳），`push: 1` 默认缓慢推近 3%，`push: 0` 关掉。字用 `tag` / `bigTitle` / `text` 叠，不要用素材自带的字。

## §4 渲染合约

每一帧只由帧号决定：不读系统时间、不用 `Math.random`、不依赖上一帧状态。这样任何一段都能单独重渲（`capture.mjs --start --end`），草稿和定稿画面一致。`node tools/capture.mjs --url engine/film.html --verify` 检查确定性。
