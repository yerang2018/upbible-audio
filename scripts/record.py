#!/usr/bin/env python3
# 업바이블 듣기용 성경 녹음 스크립트입니다. 깃허브의 자동 작업(.github/workflows/record.yml)이 실행합니다.
#   releases : 소리 파일을 올려 둘 릴리스를 만듭니다.
#   plan     : 녹음할 장을 컴퓨터 한 대가 맡을 묶음으로 나눕니다.
#   record   : 묶음 하나를 녹음해 릴리스에 올립니다. 이미 올라간 장은 건너뜁니다.
#   index    : 장마다 흩어진 "절이 시작하는 시각"을 책 단위 파일로 모읍니다.
# 구절 본문은 data/krv.json(개역한글)에서만 읽습니다.
import argparse, glob, hashlib, importlib.util, json, os, random, re, subprocess, sys, tempfile, time, wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VOICE_NAMES = {'F5': '여성 1', 'F1': '여성 2', 'M5': '남성 1', 'M2': '남성 2'}

# ---- 읽을 글 만들기 ----
DIGITS = ['', '일', '이', '삼', '사', '오', '육', '칠', '팔', '구']
def number(n):  # 1~199를 한자어 수로 읽습니다.
    hundred, ten, one = n // 100, n // 10 % 10, n % 10
    return ('백' if hundred else '') + ((DIGITS[ten] if ten > 1 else '') + '십' if ten else '') + DIGITS[one]
SPOKEN_NAMES = {'요한2서': '요한이서', '요한3서': '요한삼서'}
def intro(name, chapter):
    return f"{SPOKEN_NAMES.get(name, name)} {number(chapter)} {'편' if name == '시편' else '장'}."

NOTHING = re.compile(r'^\((없음|\d+절에 포함되어 있음)\)$')  # 본문이 없는 절은 읽지 않습니다.
CLAUSE_END = '고며니매되서여라요나면데자야'
def clean(text):
    text = text.strip()
    if NOTHING.match(text): return ''
    text = re.sub(r'[\[\]「」]', '', text)
    text = re.sub(r'[—…()]+', ', ', text)
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r'\s*,(\s*,)*\s*', ', ', text).strip(' ,')
    assert not re.search(r'\d', text), text
    return text
def split(text, limit=120):  # 긴 절은 쉼표나 말이 끊기는 곳에서 나눕니다.
    if len(text) <= limit: return [text]
    middle = len(text) / 2
    def score(i):
        return abs(i - middle) - (40 if text[i - 1] == ',' else 15 if text[i - 1] in CLAUSE_END else 0)
    spaces = [i for i, ch in enumerate(text) if ch == ' ' and 20 <= i <= len(text) - 20]
    if not spaces: return [text]
    cut = min(spaces, key=score)
    return split(text[:cut].rstrip(' ,') + ',', limit) + split(text[cut + 1:], limit)

def chapters():  # 성경 순서대로 1,189장
    books = json.load(open(os.path.join(ROOT, 'data', 'krv.json'), encoding='utf-8'))
    assert len(books) == 66
    out = []
    for book_number, book in enumerate(books, 1):
        for chapter, verses in enumerate(book['chapters'], 1):
            pieces = [split(clean(v)) if clean(v) else [] for v in verses]
            out.append({'book': book_number, 'name': book['name'], 'chapter': chapter, 'verses': pieces,
                        'key': f'{book_number:02d}-{chapter:03d}', 'chars': sum(len(p) for ps in pieces for p in ps)})
    assert len(out) == 1189
    return out
def tag(voice, book): return f"{voice.lower()}-{'ot' if book <= 39 else 'nt'}"

# ---- 깃허브 릴리스 다루기 ----
def repo(): return os.environ['GITHUB_REPOSITORY']
def gh(*args, tries=1, quiet=()):
    for attempt in range(tries):
        result = subprocess.run(['gh', *args], capture_output=True, text=True)
        if result.returncode == 0: return result.stdout
        if any(word in result.stderr for word in quiet): return None
        if attempt + 1 < tries:
            wait = min(300, 20 * 2 ** attempt)
            print(f'gh {" ".join(args[:2])} failed: {result.stderr.strip()[-200:]} / retry in {wait}s', flush=True)
            time.sleep(wait)
    raise SystemExit(f'gh {" ".join(args[:3])} failed: {result.stderr.strip()[-400:]}')
def assets(release):
    release_id = gh('api', f'repos/{repo()}/releases/tags/{release}', '-q', '.id', tries=6).strip()
    return set(gh('api', '--paginate', f'repos/{repo()}/releases/{release_id}/assets?per_page=100', '-q', '.[].name', tries=6).split())
def known_timings(voice, folder):
    os.makedirs(folder, exist_ok=True)
    gh('release', 'download', 'timings', '--repo', repo(), '-p', f'part-{voice.lower()}-*.json', '-D', folder, '--clobber',
       tries=5, quiet=('no assets match', 'no assets to download'))
    merged = {}
    for path in sorted(glob.glob(os.path.join(folder, 'part-*.json'))): merged.update(json.load(open(path)))
    return merged
def wait_for_budget(need):
    # 깃허브는 한 시간에 받는 요청 수를 정해 둡니다. 얼마 남지 않았으면 다시 채워질 때까지 기다립니다.
    try:
        left, reset = map(int, gh('api', 'rate_limit', '-q', '.resources.core | "\\(.remaining) \\(.reset)"', tries=3).split())
    except (SystemExit, ValueError): return
    print(f'github requests left this hour: {left}', flush=True)
    if left >= need + 150: return
    wait = min(3700, max(0, reset - time.time()) + random.uniform(5, 60))
    print(f'waiting {wait:.0f}s for the hourly request allowance', flush=True)
    time.sleep(wait)
def upload(release, *paths):
    wait_for_budget(2 * len(paths) + 5)
    gh('release', 'upload', release, *paths, '--repo', repo(), '--clobber', tries=12)

def releases(a):
    wanted = {'timings': ('절 시작 시각', '각 절이 소리 파일의 몇 초에서 시작하는지 적은 파일입니다.')}
    for voice in a.voices.split(','):
        for part, label in (('ot', '구약'), ('nt', '신약')):
            wanted[f'{voice.lower()}-{part}'] = (f'{VOICE_NAMES.get(voice, voice)} · {label}',
                f'개역한글 성경 {label}을 AI 목소리({voice})로 읽은 소리 파일입니다. 사람이 녹음한 것이 아닙니다.')
    for name, (title, notes) in wanted.items():
        if gh('release', 'view', name, '--repo', repo(), quiet=('release not found', 'Not Found')) is None:
            gh('release', 'create', name, '--repo', repo(), '--title', title, '--notes', notes, tries=4)
            print('created release', name, flush=True)

def plan(a):
    every = chapters()
    last = min(a.last, len(every) - 1)
    include = []
    for voice in a.voices.split(','):
        start, size = a.first, 0
        for i in range(a.first, last + 1):
            size += every[i]['chars']
            if size >= a.chunk or i == last:
                include.append({'voice': voice, 'range': f'{start}-{i}',
                    'label': f"{voice} {every[start]['name']} {every[start]['chapter']} ~ {every[i]['name']} {every[i]['chapter']}"})
                start, size = i + 1, 0
    assert 0 < len(include) <= 256, len(include)
    print(json.dumps({'include': include}, ensure_ascii=False))

def record(a):
    began = time.time()
    first, last = (int(x) for x in a.range.split('-'))
    todo = chapters()[first:last + 1]
    work = tempfile.mkdtemp()
    part_path = os.path.join(work, f'part-{a.voice.lower()}-{first:04d}-{last:04d}.json')
    timings = {}
    if a.upload:
        known = known_timings(a.voice, os.path.join(work, 'parts'))
        existing = {release: assets(release) for release in sorted({tag(a.voice, c['book']) for c in todo})}
        timings = {c['key']: known[c['key']] for c in todo if c['key'] in known and c['key'] + '.m4a' in existing[tag(a.voice, c['book'])]}
    remaining = [c for c in todo if c['key'] not in timings]
    total_chars = sum(c['chars'] for c in remaining)
    print(f'{a.voice} {a.range}: {len(todo)} chapters, {len(remaining)} to record, {total_chars} chars', flush=True)
    if not remaining: return

    import numpy as np, onnxruntime as ort
    spec = importlib.util.spec_from_file_location('helper', os.path.join(a.model, 'helper.py'))
    helper = importlib.util.module_from_spec(spec); spec.loader.exec_module(helper)
    onnx_dir = os.path.join(a.model, 'onnx')
    processor = helper.load_text_processor(onnx_dir)
    for c in remaining:  # 모델이 읽지 못하는 글자가 없는지 먼저 확인합니다.
        for pieces in [[intro(c['name'], c['chapter'])]] + c['verses']:
            for piece in pieces:
                for ch in processor._preprocess_text(piece, 'ko'):
                    assert ord(ch) < len(processor.indexer) and processor.indexer[ord(ch)] >= 0, (c['key'], ch)
    opts = ort.SessionOptions(); opts.intra_op_num_threads = a.threads or os.cpu_count() or 2
    tts = helper.TextToSpeech(helper.load_cfgs(onnx_dir), processor, *helper.load_onnx_all(onnx_dir, opts, ['CPUExecutionProvider']))
    style = helper.load_voice_style([os.path.join(a.model, 'voice_styles', a.voice + '.json')])
    sr = tts.sample_rate
    def silence(seconds): return np.zeros(int(seconds * sr), dtype=np.float32)
    def say(piece, seed):
        # 글자 수에 비해 너무 짧거나 길게 나오면 잘못 읽은 것일 수 있어 다시 만듭니다.
        first_try = None
        for attempt in range(3):
            np.random.seed((seed + attempt * 7919) % (2 ** 32))
            wav, dur = tts._infer([piece], ['ko'], style, a.steps, 1.0)
            audio = wav[0, :int(sr * float(dur[0]))]
            per_char = len(audio) / sr / max(len(piece), 1)
            if 0.07 <= per_char <= 0.40 and np.isfinite(audio).all() and np.abs(audio).max() > 0.02: return audio, attempt
            first_try = audio if first_try is None else first_try
        return first_try, -1

    pending = []  # 깃허브에 보내는 요청 수를 줄이려고 소리 파일을 10장씩 묶어 올립니다.
    def save_part():
        if a.upload:
            release_of = lambda path: tag(a.voice, int(os.path.basename(path)[:2]))
            for release in sorted({release_of(path) for path in pending}):
                upload(release, *[path for path in pending if release_of(path) == release])
            for path in pending: os.remove(path)
            pending.clear()
        json.dump(timings, open(part_path, 'w'))
        if a.upload: upload('timings', part_path)
    done_chars, made_audio, unsaved, finished = 0, 0.0, 0, 0
    for c in remaining:
        if time.time() - began > a.minutes * 60:
            print(f'time is up: {len(remaining) - finished} chapters left for the next run', flush=True); break
        started = time.time()
        seed = int(hashlib.sha1(f"{a.voice}-{c['book']}-{c['chapter']}".encode()).hexdigest()[:8], 16)
        audio, _ = say(intro(c['name'], c['chapter']), seed)
        parts, starts = [audio, silence(0.7)], []
        length = sum(len(x) for x in parts)
        for verse, pieces in enumerate(c['verses'], 1):
            starts.append(round(length / sr * 1000))
            for index, piece in enumerate(pieces):
                audio, attempt = say(piece, seed + verse * 101 + index)
                if attempt != 0: print(f"  check {c['key']} verse {verse}: {'made again' if attempt > 0 else 'kept after 3 tries'} ({len(audio) / sr:.1f}s for {len(piece)} chars)", flush=True)
                gap = silence(0.55 if index == len(pieces) - 1 else 0.18)
                parts += [audio, gap]; length += len(audio) + len(gap)
        whole = np.concatenate(parts)
        wav_path, m4a_path = os.path.join(work, c['key'] + '.wav'), os.path.join(work, c['key'] + '.m4a')
        with wave.open(wav_path, 'wb') as out:
            out.setnchannels(1); out.setsampwidth(2); out.setframerate(sr)
            out.writeframes((np.clip(whole, -1, 1) * 32767).astype('<i2').tobytes())
        # 장마다 소리 크기를 같은 기준(-18 LUFS)으로 맞추고, 튀는 소리만 눌러 줍니다.
        scan = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', '-i', wav_path, '-af', 'ebur128', '-f', 'null', '-'], capture_output=True, text=True)
        found = re.findall(r'I:\s+(-?[\d.]+) LUFS', scan.stderr)
        gain = max(-6.0, min(14.0, -18.0 - float(found[-1]))) if found else 6.0
        encode = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', wav_path, '-af', f'volume={gain:.2f}dB,alimiter=limit=0.89:level=false',
            '-ar', '44100', '-ac', '1', '-c:a', a.encoder, '-b:a', a.bitrate, '-movflags', '+faststart', m4a_path], capture_output=True, text=True)
        if encode.returncode != 0 or os.path.getsize(m4a_path) < 2000: raise SystemExit(f"encode failed {c['key']}: {encode.stderr[-300:]}")
        os.remove(wav_path)
        if a.upload: pending.append(m4a_path)
        timings[c['key']] = {'starts': starts, 'end': round(len(whole) / sr * 1000)}
        finished += 1; unsaved += 1; done_chars += c['chars']; made_audio += len(whole) / sr
        if unsaved >= 10: save_part(); unsaved = 0
        spent = time.time() - began
        print(f"{c['key']} {c['name']} {c['chapter']}: {len(whole) / sr:.0f}s audio in {time.time() - started:.0f}s, gain {gain:+.1f}dB, "
              f"{done_chars / max(total_chars, 1) * 100:.0f}% of this batch, {spent / max(made_audio, 1):.2f}s per audio second", flush=True)
    save_part()
    print(f'{a.voice} {a.range}: {finished} chapters, {made_audio / 60:.0f} min of audio in {(time.time() - began) / 60:.0f} min', flush=True)

def index(a):
    every = chapters()
    work = tempfile.mkdtemp()
    published = assets('timings')
    lines, missing = [], 0
    for voice in a.voices.split(','):
        known = known_timings(voice, os.path.join(work, voice))
        have = {release: assets(release) for release in (f'{voice.lower()}-ot', f'{voice.lower()}-nt')}
        done = {c['key'] for c in every if c['key'] in known and c['key'] + '.m4a' in have[tag(voice, c['book'])]}
        files, complete = [], 0
        for book in range(1, 67):
            of_book = [c for c in every if c['book'] == book]
            if not all(c['key'] in done for c in of_book): continue
            complete += 1
            name = f'{voice.lower()}-{book:02d}.json'
            if name in published and not a.force: continue
            path = os.path.join(work, name)
            json.dump({'voice': voice, 'book': book, 'chapters': [known[c['key']]['starts'] for c in of_book]}, open(path, 'w'), separators=(',', ':'))
            files.append(path)
        for i in range(0, len(files), 20): upload('timings', *files[i:i + 20])
        missing += len(every) - len(done)
        lines.append(f'- {VOICE_NAMES.get(voice, voice)} ({voice}): {len(done)}/{len(every)}장 녹음됨, {complete}/66권 완성')
    print('\n'.join(lines), flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'): open(os.environ['GITHUB_STEP_SUMMARY'], 'a').write('\n'.join(lines) + '\n')
    if missing: raise SystemExit(f'{missing} chapters are not recorded yet. Run the workflow again to finish them.')

p = argparse.ArgumentParser()
sub = p.add_subparsers(dest='command', required=True)
s = sub.add_parser('releases'); s.add_argument('--voices', default='F5,F1,M5,M2'); s.set_defaults(run=releases)
s = sub.add_parser('plan'); s.add_argument('--voices', default='F5,F1,M5,M2'); s.add_argument('--first', type=int, default=0)
s.add_argument('--last', type=int, default=1188); s.add_argument('--chunk', type=int, default=60000); s.set_defaults(run=plan)
s = sub.add_parser('record'); s.add_argument('--voice', required=True); s.add_argument('--range', required=True)
s.add_argument('--model', default=os.path.join(ROOT, 'model')); s.add_argument('--steps', type=int, default=8); s.add_argument('--threads', type=int, default=0)
s.add_argument('--encoder', default='aac'); s.add_argument('--bitrate', default='64k'); s.add_argument('--minutes', type=float, default=315)
s.add_argument('--upload', action='store_true'); s.set_defaults(run=record)
s = sub.add_parser('index'); s.add_argument('--voices', default='F5,F1,M5,M2'); s.add_argument('--force', action='store_true'); s.set_defaults(run=index)
a = p.parse_args()
a.run(a)
