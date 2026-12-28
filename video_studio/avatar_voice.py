"""Local Vietnamese narration conditioned on approved avatar audio."""
import hashlib
import json
import shutil
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import media, speech
from .inputs import read, write


def synthesize(scenes, reference_clip, intro_analysis, work, cache, extra_windows, aligner):
    import numpy as np
    import soundfile as sf
    from vieneu import Vieneu
    from vieneu_utils.phonemize_text import normalize_to_chunks_v3_with_gaps

    speeches = [scene.speech for scene in scenes]
    clip, path = reference_clip
    start_ms = clip.get('start_ms', 0)
    windows = [(start_ms, start_ms+clip['duration_ms']), *extra_windows]
    fingerprint = dict(version=version('vieneu'), algorithm='speech-paced-dtw-1', precision='fp32',
                       speeches=speeches,
                       sha256=clip['sha256'], windows=windows, intro=intro_analysis, aligner=aligner)
    key = hashlib.sha256(json.dumps(fingerprint, ensure_ascii=False).encode()).hexdigest()
    cache.mkdir(parents=True, exist_ok=True)
    target, timestamps = cache / (key+'.wav'), cache / (key+'.json')
    if target.is_file() and timestamps.is_file():
        data = read(timestamps)
        return target, data['words'], data['metrics']

    reference_inputs = []
    for index, (start, end) in enumerate(windows):
        if not 0 <= start < end <= media.milliseconds(path):
            raise ValueError('Mốc lấy mẫu giọng intro không hợp lệ.')
        ref = work / f'avatar-voice-reference-{index}.wav'
        media.ff('-ss', f'{start/1000:.3f}', '-i', path, '-t', f'{(end-start)/1000:.3f}',
                 '-vn', '-ac', 1, '-ar', 24000, ref)
        samples, rate = sf.read(ref, dtype='float32')
        a, b = speech.speech_bounds(samples, rate)
        reference_inputs.append(samples[max(0,a-1440):b+1440])
    reference = work / 'avatar-voice-reference.wav'
    sf.write(reference, np.concatenate([chunk for item in reference_inputs
                                         for chunk in (item, np.zeros(3600,dtype='float32'))]), 24000)
    intro_pace = intro_analysis['syllables_per_second']

    engine = Vieneu(backend='onnx', precision='fp32')
    engine.add_voice('TikAff avatar', str(reference), denoise=False)
    body = ' '.join(speeches)
    generated = engine.infer(body, voice='TikAff avatar', temperature=.45, max_chars=400, max_new_frames=520)
    untrimmed = work/'single-take.wav'
    engine.save(generated, str(untrimmed))
    samples, sample_rate = sf.read(untrimmed, dtype='float32')
    if samples.ndim != 1 or not len(samples) or not np.isfinite(samples).all():
        raise ValueError('VieNeu trả về audio không hợp lệ.')
    a, b = speech.speech_bounds(samples, sample_rate)
    padding = round(sample_rate*.055)
    raw = work/'avatar-body-raw.wav'
    sf.write(raw, samples[max(0,a-padding):b+padding], sample_rate)
    spoken_chunks, _ = normalize_to_chunks_v3_with_gaps(body, max_chars=400)
    body_syllables = speech.syllable_count(' '.join(spoken_chunks))
    target_seconds = body_syllables/intro_pace
    speed = (b-a)/sample_rate/target_seconds
    result = work/'avatar-body.wav'
    for attempt in range(3):
        # Change tempo without shifting the pitch. Always process the original take.
        media.ff('-i', raw, '-af', f'atempo={speed:.8f}', result)
        paced_samples, rate = sf.read(result, dtype='float32')
        first, last = speech.speech_bounds(paced_samples, rate)
        actual_seconds = (last-first)/rate
        if abs(actual_seconds-target_seconds) <= .020 or attempt == 2:
            break
        speed *= actual_seconds/target_seconds

    checked = work/'body-check.wav'
    media.ff('-i', result, '-ac', 1, '-ar', 16000, checked)
    duration = media.milliseconds(result)
    heard = speech.recognize(checked, duration, work, aligner)
    paced, agreement = speech.align_text(body, heard, round(first*1000/rate), round(last*1000/rate))
    if agreement < .78:
        raise ValueError(f'Whisper chỉ đối chiếu được {agreement:.0%} lời thân bài. Kiểm tra bản thu hoặc chạy lại.')
    _publish(result, target)
    measured = body_syllables/actual_seconds
    metrics = dict(reference='intro_only', reference_windows_ms=windows, synthesis='continuous_take',
                   alignment='whisper_dtw' if aligner['dtw'] else 'whisper_words',
                   alignment_match=round(agreement,4), recognized_body=' '.join(row[0] for row in heard),
                   speech_start_ms=round(first*1000/rate), speech_end_ms=round(last*1000/rate),
                   intro_syllables_per_second=intro_pace, body_syllables_per_second=round(measured,4),
                   pace_error_percent=round(abs(measured/intro_pace-1)*100,3), tempo_factor=round(speed,4))
    write(timestamps, dict(words=paced,metrics=metrics))
    return target, paced, metrics


def _publish(source, target):
    with NamedTemporaryFile(dir=target.parent, suffix='.wav', delete=False) as temporary:
        path = Path(temporary.name)
    try:
        shutil.copyfile(source, path)
        path.replace(target)
    finally:
        path.unlink(missing_ok=True)
