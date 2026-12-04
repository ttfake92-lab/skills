# 声音

层次（从上到下）：旁白 → 画面事件音效 → 实景同期声 / 天气底噪 → 配乐（旁白时自动压低约 10 dB）。全片 -14 LUFS、真峰值 -1 dBTP 以下。

## §1 旁白（Breeze）

```bash
python3 tools/tts.py voices --search 纪录片        # 也可搜：男声 / 女声 / 低沉 / 沉稳 / 旁白
python3 tools/tts.py audition --voices voc_a,voc_b,voc_c --text "<脚本里最有代表性的一句>" --out review/voices \
        --style "沉稳、克制的纪录片旁白，语速适中"
```

- 试听文件逐个发给用户，**声线由用户用耳朵选**。用户已在 setup 里选过默认声线、或明确说「用默认」，就不再试听。
- 选定后：

```bash
python3 tools/tts.py run --voice <id> --style "沉稳、克制的纪录片旁白"     # 已存在的句子跳过；--only VO07 重做一句
python3 tools/voice_treat.py apply audio/vo/*.wav --medium clean --space room --out audio/vo-t
python3 tools/tts.py timing                                                 # → design/vo.js + audio/vo-timing.json
```

- `--style` 是表演指令，用中文写。单句要不同语气：在 vo-lines.json 那一句加 `"style": "压低声音，带一点悬念"`。
- 拆句：一句旁白 ≈ 一个画面意思，长句在逗号处拆开；**不要改用户的字**。破折号、连字符改逗号（TTS 会读怪）。
- 留白：画面需要喘气的地方在那一句加 `"gap": 1.5`，或用 `"t": 秒` 固定起点（高潮镜头、实景插入前）。
- 计费：约 汉字 × 0.2 credit；`run` 之前会打印估算。`tts.py balance` 查余额。
- `voice_treat.py` 把 TTS 原声处理成统一的「干净、带一点房间感」并对齐到 -20 LUFS；纪录片用 `clean + room`，想要旧档案感用 `tape`。

## §2 音效（画面事件）

`design/sound.json` 的 `cues`：`[时间, 文件, 增益dB, "画面事件"]`。原则：**有意义的画面事件才配声**（抹平 → 地震低频，大字落下 → 毛笔或低鼓，棋子 → 落子，印章 → 盖章，转实景 → 低 whoosh），字幕变化和慢推镜头不配。范例约 60 个点，`examples/qinling/build_mix.py` 里有全表可抄时间感。

音效来源（Skill 不预配付费曲库）：
- 用户自己的音效库 / 会员曲库（Epidemic Sound、Artlist 等）：让用户下载后放进 `assets/sound/`。
- 免费：Pixabay Sound Effects（https://pixabay.com/sound-effects/ ，Pixabay 许可，免署名）、Freesound 的 CC0 音效（https://freesound.org ，筛 CC0）。下载后在 `LICENSES.csv` 记一行。
- 实在没有：低频冲击、风、雨可以用 ffmpeg 合成（`build_mix.py` 的天气底噪就是这样做的）。

`build_mix.py` 会自动去掉音效文件开头的静音（让声音准时落在画面事件上），并统一柔化高频。

## §3 配乐

`sound.json` 的 `music`：`{file, start, gain_db, fade_in, fade_out, duck}`。纪录片选：无人声、BPM 偏低、情绪有起伏（前半铺垫、高潮推起来、结尾收）。

来源（问用户选）：用户自己的曲子 / 会员曲库（Epidemic、Artlist）/ 免费曲库（Pixabay Music https://pixabay.com/music/ 、YouTube 音频库）/ 不要音乐。曲名、作者、来源、许可写进 `LICENSES.csv` 和片尾署名。

## §4 天气底噪与实景同期声

- `beds`：`[起, 止, "wind"|"rain", 增益]`，代码生成，跟着画面里的天气走（沙尘、寒潮 → wind，雨季 → rain）。
- `inserts`：`[id, 起, 止, 增益(可选，默认 -15)]`，`footage.py` 抽出来的实景同期声（雨声、风声、锅里沸腾），低音量垫在下面，让实景「活」起来。

## §5 混音

```bash
python3 tools/build_mix.py           # → audio/master-<version>.wav，review/sound-audit.md
```

每次改动把 `sound.json` 的 `version` 加一（v1 → v2），旧版本保留，方便回退。缺文件的音效会被跳过并在对表里标「静音」。
