// 这条片子的全部镜头。引擎（engine/film.html）把工具箱 K 传进来，这里返回 { title, duration, shots, inserts }。
// 起步示例：用秦岭地形做的 24 秒小样，演示每一种常用写法。照着改，不要从零写。
//
// 镜头 shot：{ t0, t1, name, from:[经,纬,高], to:[经,纬,高], at0:[经,纬], at1:[经,纬], fov, mesh:'wide'|'fine', fx(u,t), ov(u,t) }
//   - from/to：摄像机位置（高度单位见 region.js 的 span）；at0/at1：看向哪里。只做平稳推拉/平移，不环绕、不晃
//   - 上北下南：摄像机放在目标的南边（纬度更小）往北看，北方就在画面上方
//   - fx(u)：这一镜的地形效果，u 是镜头内进度 0→1。可用键：
//       hl 重点区域高亮 · flat 抹平 · ridge 山脊高亮 · frost 结霜 · summer 夏季 · desert 荒漠 · glow 富庶暖光
//       paint 青绿绢本（1 = 古代地图）· paintC 洇开中心 · haze 空气透视 · dim 压暗 · sunWarm 暖色低角度阳光 · zones [0..1 ×4]
//   - ov(u, t)：叠加层（地名、箭头、棋子、大字）。用 K 里的工具画，字永远由代码画
// 实景插入 insert：{ id, t0, t1, nf, skip, ov(u) } —— 帧在 assets/inserts/<id>/，用 scripts/footage.py 拆
export default function film(K) {
  const { W, H, S, P, text, label, pin, route, token, seal, tag, bigTitle, ease, eo, win } = K;
  const shots = [
    { t0: 0, t1: 4.2, name: '俯冲找到盆地', from: P(106.0, 24.6, 80), to: P(106.0, 26.4, 44), at0: [106.3, 32.2], at1: [106.4, 32.6], fov: 38, mesh: 'fine',
      fx: u => ({ hl: ease((u - .35) / .4) }),
      ov: u => label('四川盆地', 105.1, 30.3, { alpha: eo((u - .5) / .25) }) },
    { t0: 4.2, t1: 8.2, name: '抹平秦岭', from: P(106.0, 26.4, 44), to: P(106.0, 26.0, 48), at0: [106.4, 32.6], at1: [106.4, 32.6], fov: 38, mesh: 'fine',
      fx: u => ({ flat: ease((u - .15) / .5), hl: 1 - ease((u - .5) / .4) }),
      ov: u => { text('如果没有秦岭', W / 2, H * .42, { size: 120, font: 'Brush', color: '#b3261e', alpha: eo((u - .45) / .2), halo: 14, haloColor: 'rgba(255,255,255,.55)' }); } },
    { t0: 8.2, t1: 14.0, name: '大地图：山在两块平地之间', from: P(106.7, 22.0, 72), to: P(106.8, 24.0, 54), at0: [106.7, 32.0], at1: [106.9, 32.6], fov: 34, mesh: 'wide',
      fx: u => ({ ridge: ease((u - .3) / .5), haze: .004, hl: ease((u - .1) / .3) }),
      ov: u => {
        pin('西安', 108.94, 34.34, eo((u - .45) / .2), '关中平原'); pin('成都', 104.07, 30.67, eo((u - .5) / .2));
        const [x, y] = K.proj(107.0, 33.9, .6);
        text('秦  岭', x, y - 60 * S, { size: 72, font: 'Serif', weight: 800, letter: 10, alpha: eo((u - .45) / .25), shadow: 'rgba(0,0,0,.6)', blur: 20 });
      } },
    { t0: 14.0, t1: 19.2, name: '洇成古地图：北军南下', from: P(107.0, 26.8, 34), to: P(107.0, 27.6, 30), at0: [106.1, 31.5], at1: [106.3, 31.7], fov: 36, mesh: 'wide',
      fx: u => ({ paint: ease(u / .35), zones: [ease((u - .3) / .3), ease((u - .3) / .3), 0, 0] }),
      ov: u => {
        token('秦', 108.94, 34.4, '#2f5f8a', eo((u - .35) / .12), { pop: 1 });
        route([[108.9, 34.2], [108.2, 33.4], [107.0, 32.6], [105.8, 31.4], [104.3, 30.8]], ease((u - .45) / .45), { color: '#a5241a', w: 6 });
        pin('成都', 104.07, 30.67, eo((u - .6) / .2), '巴蜀');
      } },
    { t0: 19.2, t1: 24.0, name: '收束标题', from: P(107.6, 31.3, 16), to: P(107.6, 31.5, 13), at0: [107.6, 33.7], at1: [107.6, 33.7], fov: 38, mesh: 'fine',
      fx: () => ({ haze: .012, sunWarm: .8 }),
      ov: u => { seal('地理底牌', W * .78, H * .32, eo((u - .45) / .15)); } },
  ];
  const inserts = [
    // 例：{ id: 'I01', t0: 8.2, t1: 11.5, ov: u => tag('秦岭', '中国南北的分界', u) },
    // 例：{ id: 'I02', t0: 15, t1: 19, ov: u => bigTitle('剑门关', '一夫当关  万夫莫开', u) },
  ];
  return { title: '起步示例', duration: 24, shots, inserts };
}
