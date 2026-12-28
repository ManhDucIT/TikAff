from . import media
from .inputs import digest, read, source_path


def outro_prompt(visuals, dialogue, language):
    if not dialogue.strip():
        return visuals
    if language == 'vi':
        return (
            'Tạo một cảnh kết độc lập có tiếng. Lời thoại duy nhất, nói nguyên văn bằng tiếng Việt:\n'
            f'“{dialogue.strip()}”\n\n'
            'Ảnh tĩnh đính kèm là khung hình đầu để khớp nhân vật, bối cảnh và bố cục. '
            'Bắt đầu với môi khép nhẹ, rồi tạo khẩu hình mới đồng bộ với câu trên, giọng Việt trẻ trung và dịu dàng. '
            'Không nói lại lời chào, câu hỏi mở đầu hay bất kỳ lời thoại nào từ cảnh intro. '
            'Phát âm rõ từng từ theo đúng thứ tự, ngắt nhẹ theo dấu câu. '
            'Không thêm từ, không diễn đạt lại, không đọc thành tiếng các chỉ dẫn.\n\n'
            f'Hình ảnh và diễn xuất\n{visuals.strip()}'
        )
    return (
        'Create a standalone outro shot with sound. The only spoken line, verbatim in Vietnamese:\n'
        f'“{dialogue.strip()}”\n\n'
        'Use the attached still as the first frame to match the actor, setting and composition. '
        'Start with relaxed, closed lips, then generate fresh lip movement for that exact line, '
        'in a youthful, gentle Vietnamese voice. Do not repeat any greeting, opening question or dialogue from the intro. '
        'Articulate every word in order, with a short pause at the punctuation. '
        'Do not add words, paraphrase or speak the directions.\n\n'
        f'Visuals and performance\n{visuals.strip()}'
    )


def describe(path, file, kind, source, options):
    info = media.probe(path)
    if not any(track['codec_type'] == 'video' for track in info['streams']):
        raise ValueError(f'{path.name} không có video.')
    transcript = path.with_suffix('.txt')
    item = dict(id=f'{source}:{file}', use_original_audio=True, actor_id='reviewer_01',
                voice_group='default', enabled=True, transcript='')
    item.update(options)
    if transcript.is_file():
        item['transcript'] = transcript.read_text(encoding='utf-8').strip()
    if item['transcript']:
        item['verified_transcript'] = item['transcript']
    if type(item['use_original_audio']) is not bool:
        raise ValueError(f'use_original_audio của {path.name} phải là true hoặc false.')
    source_duration = round(float(info['format']['duration'])*1000)
    start_ms = item.get('start_ms', 0)
    end_ms = item.get('end_ms', source_duration)
    if type(start_ms) is not int or type(end_ms) is not int or not 0 <= start_ms < end_ms <= source_duration:
        raise ValueError(f'Khoảng start_ms/end_ms không hợp lệ cho {path.name}.')
    item.update(file=file, source=source, type=kind, start_ms=start_ms, end_ms=end_ms,
                duration_ms=end_ms-start_ms,
                has_audio=any(track['codec_type']=='audio' for track in info['streams']),
                sha256=digest(path))
    return item


def clip_path(job, clip):
    if clip.get('source') != 'job' or clip['file'] not in ('intro.mp4', 'outro.mp4'):
        raise ValueError('Cần đặt clip riêng cạnh storyboard của job và chạy lại video approve.')
    return source_path(job/'01_input'/'avatar', clip['file'])


def select(job, story):
    root = job/'01_input'/'avatar'
    local_files = [root/'intro.mp4', root/'outro.mp4']
    if all(path.is_file() for path in local_files):
        catalog = root/'catalog.json'
        configured = {item['file']: item for item in read(catalog)['clips']} if catalog.is_file() else {}
        clips = [describe(path, path.name, path.stem, 'job', configured.get(path.name, {}))
                 for path in local_files]
        for clip in clips:
            speech = getattr(story,clip['type']+'_speech').strip()
            if clip['use_original_audio'] and not clip['has_audio']:
                raise ValueError(f'{clip["file"]} thiếu audio. Đặt use_original_audio=false nếu clip chỉ có cử chỉ.')
            if not clip['use_original_audio'] and not speech:
                raise ValueError(f'Cần lời thoại {clip["type"]}_speech cho {clip["file"]}.')
            if clip['use_original_audio'] and not clip['transcript']:
                clip['transcript'] = speech
        return clips

    return []
