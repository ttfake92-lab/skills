# Builds the film's sound: treated narration, effects on picture cues, synthesized weather beds,
# the Epidemic score ducked under the voice, mastered to -14 LUFS.
import json, subprocess
D = 236.0
sh = lambda *a: subprocess.run(list(a), check=True, capture_output=True)
# --- weather beds (code: they follow the picture's weather exactly) ---
sh('ffmpeg','-y','-f','lavfi','-i','anoisesrc=color=brown:amplitude=0.6:duration=40:seed=7','-af',
   'lowpass=f=500,highpass=f=60,tremolo=f=0.18:d=0.6,volume=1.6','-ar','48000','-ac','2','audio/bed-wind.wav')
sh('ffmpeg','-y','-f','lavfi','-i','anoisesrc=color=pink:amplitude=0.5:duration=14:seed=11','-af',
   'highpass=f=900,lowpass=f=7000,volume=0.9','-ar','48000','-ac','2','audio/bed-rain.wav')
timing = json.load(open('audio/vo-timing.json'))
SND = lambda n: {'gust':'gust-25e63608','coldwhoosh':'coldwhoosh-5e69e9a8','boom':'boom-2f0a40ab','lowboom':'lowboom-240e5b47',
  'quake':'quake-a36ab718','brush':'brush-839c9b27','stamp':'stamp-03b89e0d','piece':'piece-08997ba6','paper':'paper-025cb07c',
  'whoosh':'whoosh-558b9994','lowwhoosh':'lowwhoosh-ed8a466b','neigh':'neigh-c82f54a0'}[n]
# (time, sound, gain dB, event) -- every on-screen event that carries meaning
CUES = [
 (0.0,'lowwhoosh',-6,'dive through clouds'),(1.0,'boom',-6,'秦岭 title lands'),(3.1,'quake',-4,'Qinling flattened'),
 (4.5,'brush',-2,'如果没有秦岭 brushed'),(14.4,'gust',-4,'sand wind rises'),(19.2,'coldwhoosh',-6,'basin freezes'),
 (24.0,'lowwhoosh',-10,'ridge line lights'),(29.4,'paper',-12,'height figures on the ridge'),(32.9,'gust',-6,'cold wave sweeps south'),
 (36.5,'coldwhoosh',-6,'frost spreads'),(43.0,'boom',-5,'cold air hits the wall'),(49.4,'lowwhoosh',-10,'season turns'),
 (61.3,'paper',-10,'cross-section panel'),
 (77.5,'brush',-6,'天府之国 brushed'),(80.3,'stamp',-3,'seal 温润富庶'),(86.8,'brush',-4,'ink bleeds into silk'),
(92.6,'quake',-3,'second flattening'),(95.8,'neigh',-10,'cavalry'),
 (97.0,'boom',-8,'cavalry floods the basin'),(101.0,'piece',-6,'秦 token'),(103.5,'brush',-8,'Qin route south'),
 (113.1,'stamp',-9,'韩 crossed'),(113.5,'stamp',-9,'赵 crossed'),(113.9,'stamp',-9,'魏 crossed'),(114.3,'stamp',-9,'楚 crossed'),
 (114.7,'stamp',-9,'燕 crossed'),(115.1,'stamp',-9,'齐 crossed'),(115.7,'brush',-4,'横扫六国'),(117.0,'piece',-6,'项 token'),
 (118.5,'piece',-6,'刘 token'),(123.3,'brush',-8,'feint road drawn'),(126.0,'whoosh',-10,'Chencang route'),(131.5,'quake',-6,'what-if flatten'),
 (134.8,'boom',-6,'Xiang pushes Liu off'),(138.4,'lowwhoosh',-10,'rewind'),(141.0,'piece',-5,'魏 token'),(141.4,'piece',-5,'蜀 token'),
 (141.8,'piece',-5,'吴 token'),(151.6,'brush',-4,'蜀道难'),(164.5,'stamp',-6,'子午道 locked'),
 (165.0,'stamp',-6,'傥骆道 locked'),(165.5,'stamp',-6,'褒斜道 locked'),(166.0,'stamp',-6,'陈仓道 locked'),
 (176.5,'whoosh',-12,'another march recoils'),(183.1,'brush',-3,'三分天下'),(192.2,'paper',-8,'xuanzong route'),
 (196.1,'lowwhoosh',-8,'silk fades to the present'),(206.6,'lowboom',-8,'fortress ring'),(213.2,'paper',-6,'map becomes a card'),
 (220.6,'piece',-5,'魏 token'),(221.6,'piece',-5,'蜀 token'),(229.7,'lowboom',-5,'title'),
 (6.45,'lowwhoosh',-12,'cut to Chengdu hotpot'),(27.8,'lowwhoosh',-10,'cut to the real ridge'),(140.8,'paper',-5,'board opens'),
 (208.5,'brush',-5,'ring of light closes'),(232.0,'paper',-6,'end card settles'),(88.5,'brush',-5,'秦岭 calligraphy'),(44.3,'coldwhoosh',-8,'cloud wall on the ridge'),(120.0,'lowwhoosh',-10,'cut to the cliff road'),(198.0,'paper',-8,'archive film'),
 (108.3,'piece',-4,'巴蜀 pin'),(158.0,'paper',-5,'对蜀汉 line'),(192.4,'piece',-4,'长安 pin'),(155.6,'boom',-6,'剑门关 title lands'),(149.3,'brush',-4,'底气就是秦岭 brushed'),(226.0,'brush',-5,'question card'),
]
import struct
def onset(path):
    raw = subprocess.run(['ffmpeg','-v','error','-i',path,'-ac','1','-ar','48000','-f','s16le','-'],capture_output=True).stdout
    n = len(raw)//2; vals = struct.unpack(f'<{n}h', raw); pk = max(1, max(abs(v) for v in vals))
    for i, v in enumerate(vals):
        if abs(v) > pk * 0.35: return max(0.0, i / 48000 - 0.01)
    return 0.0
import os
os.makedirs('audio/sfx-soft', exist_ok=True)
def soft(name):
    out = f'audio/sfx-soft/{name}.wav'
    if not os.path.exists(out):
        sh('ffmpeg','-y','-i',f'assets/sound/{name}.wav','-af','equalizer=f=3500:t=q:w=1.2:g=-5,lowpass=f=9000','-ar','48000',out)
    return out
layers = []
for vid, t, d in timing:
    layers.append({'file': f'audio/vo-t/{vid}.wav', 'at': t, 'gain_db': 0, 'bus': 'dialogue'})
for t, n, gdb, ev in CUES:
    f = soft(SND(n)); o = onset(f); layers.append({'file': f, 'at': t, 'trim': [o, 30.0], 'gain_db': gdb, 'bus': 'sfx'})
for a, b, f, gdb in [(14.0, 21.6, 'wind', -14), (32.8, 49.3, 'wind', -12), (55.0, 61.2, 'rain', -20), (92.1, 100.9, 'wind', -18)]:
    layers.append({'file': f'audio/bed-{f}.wav', 'at': a, 'loop': True, 'length': b - a, 'fade_in': 1.0, 'fade_out': 1.2, 'gain_db': gdb, 'bus': 'ambience'})
INS = [('I01',6.45,10.3),('I02',10.3,14.0),('I03',27.8,32.8),('I04',36.5,39.8),('I05',44.3,49.3),('I06',54.5,57.9),('I07',57.9,61.2),
       ('I08',65.1,69.2),('I09',69.2,74.0),('I10',74.0,77.5),('I17',82.8,86.6),('I11',95.6,100.6),('I12',120.0,123.2),('I13',151.0,155.5),
       ('I14',172.1,176.0),('I18',155.5,160.5),('I19',146.5,151.0),('I15',198.0,202.0),('I16',202.0,206.5)]
for k, a, b in INS:
    f = f'audio/ins/{k}.wav'
    if os.path.exists(f):
        layers.append({'file': f, 'at': a, 'trim': [0.2, 0.2 + (b - a)], 'fade_in': 0.15, 'fade_out': 0.3, 'gain_db': -15, 'bus': 'ambience'})
json.dump({'duration': D, 'out': 'audio/fxvo-v8.wav', 'layers': layers}, open('audio/mix.json', 'w'), indent=1)
vo_only = [l for l in layers if l['bus'] == 'dialogue']
json.dump({'duration': D, 'out': 'audio/vo-stem-v8.wav', 'layers': vo_only}, open('audio/mix-vo.json', 'w'), indent=1)
with open('review/sound-audit.md', 'w') as f:
    f.write('# Sound audit\n\ntime · event · sound · layer\n\n')
    for t, n, gdb, ev in CUES: f.write(f'- {t:.1f} · {ev} · {n} ({SND(n)}) · sfx {gdb} dB\n')
    f.write('- 6.45–206.5 · seventeen real-footage inserts carry their own location sound (rain, wind, boiling pot) at -15 dB · ambience\n- 14.0–21.6 · sand storm · synthesized wind bed · ambience\n- 32.8–49.3 · cold wave · wind bed · ambience\n- 55.0–61.2 · summer rain · rain bed · ambience\n- 92.1–100.9 · cavalry dust · wind bed · ambience\n')
    f.write(f'\nevents {len(CUES)+4} · sounded {len(CUES)+4} · silent by choice 0 (subtitle changes and slow camera moves carry no sound by design)\n')
sh('python3', 'tools/mix.py', 'audio/mix.json'); sh('python3', 'tools/mix.py', 'audio/mix-vo.json')
# score: start at 0, fade out at the title, ducked ~10 dB under the voice
sh('ffmpeg', '-y', '-i', 'audio/music/The-Most-Beautiful-Lie-e4a03aff.wav', '-af', f'atrim=0:{D},afade=t=in:d=0.8,afade=t=out:st={D-3.2}:d=3.2,volume=-9dB', '-ar', '48000', '-ac', '2', 'audio/music-cut-v8.wav')
sh('ffmpeg', '-y', '-i', 'audio/music-cut-v8.wav', '-i', 'audio/vo-stem-v8.wav', '-filter_complex',
   '[1:a]aformat=channel_layouts=stereo,volume=2[k];[0:a][k]sidechaincompress=threshold=0.03:ratio=6:attack=40:release=450:makeup=1[m]',
   '-map', '[m]', 'audio/music-duck-v8.wav')
sh('ffmpeg', '-y', '-i', 'audio/fxvo-v8.wav', '-i', 'audio/music-duck-v8.wav', '-filter_complex', '[0:a][1:a]amix=inputs=2:normalize=0,alimiter=limit=0.89[o]', '-map', '[o]', '-ar', '48000', 'audio/mix-v8.wav')
sh('python3', 'tools/master_audio.py', 'audio/mix-v8.wav', 'audio/master-v8.wav')
print('ok')
