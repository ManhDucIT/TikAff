import asyncio
import hashlib
import inspect
import re

from .inputs import read, write

VOICE = 'vi-VN-HoaiMyNeural'


def estimated(tokens, start, end):
    weights = [max(2, len(t.strip('.,?!'))) + (4 if t.endswith(('.', '?', '!')) else 2 if t.endswith(',') else 0)
               for t in tokens]
    total = sum(weights)
    elapsed = 0
    result = []
    for token, weight in zip(tokens, weights):
        result.append([token, start + round((end-start)*elapsed/total),
                       start + round((end-start)*(elapsed+weight)/total)])
        elapsed += weight
    return result


def align(text, events, duration):
    tokens = text.split()
    words = [e for e in events if e['type'] == 'WordBoundary']
    canonical = lambda value: re.sub(r'[^\w]', '', value.casefold())
    if len(words) == len(tokens) and all(canonical(t) == canonical(w['text']) for t, w in zip(tokens, words)):
        rows = [[t, w['offset']//10000, (w['offset']+w['duration'])//10000] for t, w in zip(tokens, words)]
        if all(0 <= a < b <= duration + 25 for _, a, b in rows) and all(a[1] <= b[1] for a,b in zip(rows, rows[1:])):
            return [[t,a,min(b,duration)] for t,a,b in rows], 'WordBoundary'
    sentences = [e for e in events if e['type'] == 'SentenceBoundary']
    parts = re.split(r'(?<=[.!?])\s+', text.strip())
    if len(parts) == len(sentences) and all(canonical(p) == canonical(e['text']) for p,e in zip(parts,sentences)):
        rows = []
        for part, event in zip(parts, sentences):
            start = event['offset']//10000
            end = min(duration, (event['offset'] + event['duration'])//10000)
            if not 0 <= start < end or (rows and start < rows[-1][2]):
                break
            rows.extend(estimated(part.split(), start, end))
        else:
            return rows, 'SentenceBoundary'
    return estimated(tokens, min(80, duration//10), max(duration-80, duration//2)), 'estimated_syllables'


async def synthesize(text, rate, cache):
    import edge_tts
    from importlib.metadata import version
    key = hashlib.sha256(f"{version('edge-tts')}:{VOICE}:{rate}:{text}".encode()).hexdigest()
    cache.mkdir(parents=True, exist_ok=True)
    audio, metadata = cache / (key+'.mp3'), cache / (key+'.json')
    if audio.is_file() and metadata.is_file():
        return audio, read(metadata)
    options = {'rate': f'{rate:+d}%'}
    if 'boundary' in inspect.signature(edge_tts.Communicate).parameters:
        options['boundary'] = 'WordBoundary'
    for attempt in range(3):
        temporary = audio.with_suffix('.part')
        try:
            events = []
            request = edge_tts.Communicate(text, VOICE, **options)
            with temporary.open('wb') as stream:
                async with asyncio.timeout(45):
                    async for event in request.stream():
                        if event['type'] == 'audio':
                            stream.write(event['data'])
                        else:
                            events.append(event)
            if not temporary.stat().st_size:
                raise ValueError('Edge TTS không trả audio.')
            temporary.replace(audio)
            write(metadata, events)
            return audio, events
        except Exception:
            temporary.unlink(missing_ok=True)
            if attempt == 2:
                raise
            await asyncio.sleep(2**attempt)


def stamp(ms, separator):
    seconds, fraction = divmod(ms, 1000)
    minutes, sec = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f'{hours:02}:{minute:02}:{sec:02}{separator}{fraction:03}'


def subtitles(path, groups, hook, *, hook_start=0, hook_end=3000, avatar_windows=()):
    import pysubs2
    doc = pysubs2.SSAFile()
    doc.info.update(PlayResX=1080, PlayResY=1920, WrapStyle=0)
    doc.styles['Default'] = pysubs2.SSAStyle(fontname='Arial', fontsize=65, bold=True,
        primarycolor=pysubs2.Color(255,255,255), secondarycolor=pysubs2.Color(255,214,64),
        outlinecolor=pysubs2.Color(12,16,20), outline=4, shadow=1, marginv=254, marginl=90, marginr=90)
    doc.styles['Hook'] = pysubs2.SSAStyle(fontname='Arial', fontsize=77, bold=True,
        primarycolor=pysubs2.Color(255,255,255), outlinecolor=pysubs2.Color(20,30,30),
        outline=5, alignment=pysubs2.Alignment.TOP_CENTER, marginv=225, marginl=90, marginr=90)
    doc.styles['Avatar'] = doc.styles['Default'].copy()
    doc.styles['Avatar'].marginv = round(1920*(1-.78))
    def escape(s):
        return s.replace('\\', '／').replace('{', '｛').replace('}', '｝')
    if hook and hook_end > hook_start:
        doc.events.append(pysubs2.SSAEvent(start=hook_start, end=hook_end, text=escape(hook), style='Hook'))
    cues = []
    for rows, highlight in groups:
        start, end = rows[0][1], rows[-1][2]
        style = 'Avatar' if any(a <= start < b for a,b in avatar_windows) else 'Default'
        plain = ' '.join(x[0] for x in rows)
        cues.append((start,end,plain))
        if highlight:
            for index, (_, a, _) in enumerate(rows):
                b = rows[index+1][1] if index+1 < len(rows) else end
                if b > a:
                    text = ' '.join((r'{\c&H40D6FF&}'+escape(word)+r'{\c}' if i == index else escape(word))
                                    for i,(word,_,_) in enumerate(rows))
                    doc.events.append(pysubs2.SSAEvent(start=a,end=b,text=text,style=style))
        else:
            doc.events.append(pysubs2.SSAEvent(start=start,end=end,text=escape(plain),style=style))
    doc.sort()
    doc.save(path/'subtitles.ass')
    for ext, separator in [('srt',','), ('vtt','.')]:
        out = ['WEBVTT\n\n'] if ext == 'vtt' else []
        for index,(start,end,body) in enumerate(cues,1):
            out.append(f'{index}\n{stamp(start, separator)} --> {stamp(end, separator)}\n{body}\n\n')
        (path/f'subtitles.{ext}').write_text(''.join(out), encoding='utf-8')
