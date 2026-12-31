"""Measure real speech and align Vietnamese captions locally with whisper.cpp."""
import re
import shutil
import subprocess
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

from . import audio, media
from .inputs import read

LEAD_MS = 90
TAIL_MS = 100
WHISPER_HOME = Path(__file__).resolve().parents[1]/'.tools'/'whisper'


def syllable_count(text):
    return len(re.findall(r'[^\W_]+', text, flags=re.UNICODE))


def speech_bounds(samples, rate):
    import numpy as np

    window = max(1, rate // 100)
    padded = np.pad(samples, (0, (-len(samples)) % window))
    levels = np.sqrt(np.mean(padded.reshape(-1, window)**2, axis=1))
    strong = np.quantile(levels, .95)
    noise = min(strong*.30, np.quantile(levels, .10)*2.5)
    active = levels > max(.003, strong*.10, noise)
    # Reject isolated clicks, while retaining short quiet consonants next to speech.
    runs = np.flatnonzero(np.convolve(active, [1, 1, 1], mode='valid') == 3)
    if not runs.size:
        raise ValueError('Không tìm thấy tiếng nói trong đoạn âm thanh.')
    return runs[0]*window, min(len(samples), (runs[-1]+3)*window)


def local_aligner(settings, legacy_cache):
    if settings is None:
        model = next((folder/'ggml-small-q5_1.bin' for folder in (WHISPER_HOME,legacy_cache)
                      if (folder/'ggml-small-q5_1.bin').is_file()),None)
        candidates = (WHISPER_HOME/'whisper-cli', shutil.which('whisper-cli'), legacy_cache/'whisper-cli')
        executable = next((path for path in candidates if path and Path(path).is_file()),None)
        if model is None or executable is None:
            return None
        settings = dict(exe=str(executable), model=str(model), dtw='small')
    executable, model = (Path(settings[key]).expanduser().resolve() for key in ('exe','model'))
    if not executable.is_file() or not model.is_file():
        raise ValueError('Không tìm thấy Whisper CLI hoặc mô hình đã cấu hình trong voice.json.')
    return dict(exe=str(executable), model=str(model), dtw=settings.get('dtw'),
                model_size=model.stat().st_size, model_mtime_ns=model.stat().st_mtime_ns)


def _word_chunks(tokens):
    text, start, end = '', None, None
    for token in tokens:
        part = token['text']
        if re.fullmatch(r'\[_[A-Z][A-Z0-9_]*\]', part.strip()):
            continue
        if part[:1].isspace() and text.strip():
            yield text.strip(), start, end
            text, start, end = '', None, None
        text += part
        if token.get('t_dtw_start', -1) >= 0 and syllable_count(part):
            if start is None:
                start = token['t_dtw_start'] * 10
            end = token['t_dtw'] * 10
    if text.strip():
        yield text.strip(), start, end


def recognize(track, duration, work, aligner):
    output = work/track.stem
    command = [aligner['exe'], '-m', aligner['model'], '-l', 'vi', '-t', '4', '-ng', '-sns']
    if aligner['dtw']:
        command += ['-nfa', '-dtw', aligner['dtw'], '-ojf']
    else:
        command += ['-sow', '-ml', '1', '-oj']
    try:
        subprocess.run([*command, '-of', str(output), str(track)],
                       capture_output=True, text=True, check=True, timeout=900)
    except subprocess.CalledProcessError as error:
        raise ValueError(f'Whisper không đọc được âm thanh {track.name}: {error.stderr[-600:]}') from error
    rows = []
    for phrase in read(output.with_suffix('.json'))['transcription']:
        start, end = (min(duration, phrase['offsets'][key]) for key in ('from','to'))
        tokens = phrase['text'].split()
        if not tokens or start >= end:
            continue
        timings = list(_word_chunks(phrase.get('tokens', []))) if aligner['dtw'] else []
        if [row[0] for row in timings] != tokens or any(a is None or b is None for _,a,b in timings):
            timings = audio.estimated(tokens, start, end)
        rows.extend(timings)
    return bounded_rows(rows, 0, duration)


def bounded_rows(rows, start, end):
    # Keep every recognized word even if Whisper assigns zero duration at a segment boundary.
    result = []
    next_start = start
    for index, (word, a, b) in enumerate(rows):
        remaining = len(rows)-index-1
        a = min(end-remaining-1, max(next_start, a))
        b = min(end-remaining, max(a+1, b))
        result.append([word,a,b])
        next_start = a+1
    for left, right in zip(result, result[1:]):
        left[2] = min(left[2], right[1])
    return result


def _normalized(token):
    return ''.join(c for c in unicodedata.normalize('NFD',token.casefold()) if c.isalnum()).replace('đ','d')


def hook_repeats_dialogue(hook, *dialogue):
    def words(text):
        return [_normalized(word) for word in re.findall(r'[^\W_]+', text)]

    hook_words = words(hook)
    if not hook_words:
        return False
    for line in dialogue:
        spoken = words(line)
        if hook_words == spoken:
            return True
        if len(hook_words) >= 4:
            blocks = SequenceMatcher(None, hook_words, spoken, autojunk=False).get_matching_blocks()
            if sum(block.size for block in blocks) >= .8*len(hook_words) and max(block.size for block in blocks) >= 4:
                return True
    return False


def outro_needs_listening(expected, recognized):
    # Review the opening separately so a correct ending cannot hide swapped opening words.
    wanted = [word for token in expected.split() if (word := _normalized(token))]
    heard = [word for token in recognized.split() if (word := _normalized(token))]
    if not wanted:
        return False
    return (SequenceMatcher(None, wanted, heard, autojunk=False).ratio() < .75
            or SequenceMatcher(None, wanted[:8], heard[:8], autojunk=False).ratio() < .85)


def align_text(text, heard, start, end):
    """Use the approved spelling and speech anchors, interpolating only unmatched words."""
    words = text.split()
    digits = dict(zip('0123456789','khong mot hai ba bon nam sau bay tam chin'.split()))

    def key(word):
        token = _normalized(word)
        return 'cm' if token == 'xentimet' else digits.get(token, token)

    matcher = SequenceMatcher(None, [key(w) for w in words], [key(row[0]) for row in heard], autojunk=False)
    rows = []
    for tag, a, b, x, y in matcher.get_opcodes():
        if tag == 'equal':
            rows.extend([word, row[1], row[2]] for word, row in zip(words[a:b], heard[x:y]))
        elif a < b:
            left = heard[x][1] if x < y else heard[x-1][2] if x else start
            right = heard[y-1][2] if x < y else heard[y][1] if y < len(heard) else end
            rows.extend(audio.estimated(words[a:b], left, max(left, right)))
    matches = sum(block.size for block in matcher.get_matching_blocks())
    return bounded_rows(rows, start, end), matches/max(1,len(words))


def analyze_avatar(path, clip, transcript, work, aligner):
    import soundfile as sf

    start = clip['start_ms']
    full = work/f"{clip['type']}-original.wav"
    media.ff('-ss', f'{start/1000:.3f}', '-i', path, '-t', f"{clip['duration_ms']/1000:.3f}",
             '-vn', '-ac', 1, '-ar', 16000, full)
    samples, rate = sf.read(full, dtype='float32')
    a, b = speech_bounds(samples, rate)
    a = clip['speech_start_ms']-start if 'speech_start_ms' in clip else round(a*1000/rate)
    b = clip['speech_end_ms']-start if 'speech_end_ms' in clip else round(b*1000/rate)
    if not 0 <= a < b <= clip['duration_ms']:
        raise ValueError(f'Mốc thoại của {path.name} nằm ngoài đoạn clip đã chọn.')
    left, speech_right = max(0,a-LEAD_MS), min(clip['duration_ms'],b+TAIL_MS)
    cropped = work/f"{clip['type']}-speech.wav"
    sf.write(cropped, samples[round(left*rate/1000):round(speech_right*rate/1000)], rate)
    heard = recognize(cropped, speech_right-left, work, aligner)
    if not heard:
        raise ValueError(f'Whisper không nhận được lời thoại trong {path.name}.')
    rows = bounded_rows(heard, a-left, speech_right-left)
    if transcript:
        rows, agreement = align_text(transcript, rows, a-left, speech_right-left)
        if agreement < .65:
            raise ValueError(f'Lời trong {path.stem}.txt hoặc catalog khác nhiều so với audio của {path.name}.')
    # Keep the complete outro ending, including quiet words and the closing gesture.
    right = clip['duration_ms'] if clip['type'] == 'outro' else speech_right
    trimmed = dict(clip, start_ms=start+left, end_ms=start+right, duration_ms=right-left)
    detail = dict(source='whisper_dtw' if aligner['dtw'] else 'whisper_words', speech_start_ms=a-left,
                  speech_end_ms=b-left, source_start_ms=start+left, source_end_ms=start+right,
                  transcript=' '.join(row[0] for row in rows),
                  syllables_per_second=round(syllable_count(transcript or ' '.join(row[0] for row in rows))*1000/(b-a), 4))
    if clip['type'] == 'outro':
        detail['recognized_transcript'] = ' '.join(word for word,_,_ in heard)
    return trimmed, rows, detail
