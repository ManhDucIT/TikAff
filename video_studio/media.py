import json
import math
import subprocess
import re
from pathlib import Path
from tempfile import TemporaryDirectory

W, H, FPS = 1080, 1920, 30
AUDIO_RATE = 48000
SAMPLES_PER_FRAME = AUDIO_RATE // FPS
FINAL_LUFS = -14.0
VOICE_LUFS = -14.5
MUSIC_LUFS = -23.5


def ff(*args, cwd=None):
    subprocess.run(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-y',*map(str,args)],
                   cwd=cwd, check=True)


def probe(path):
    return json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)]))


def milliseconds(path):
    return round(float(probe(path)['format']['duration'])*1000)


def extract_reference_frame(source, target, at_ms):
    info = probe(source)
    video = next((stream for stream in info['streams'] if stream['codec_type'] == 'video'
                  and not stream.get('disposition', {}).get('attached_pic')), None)
    if video is None:
        raise ValueError(f'{source.name} không có luồng hình ảnh.')
    duration = video.get('duration')
    if duration and duration != 'N/A':
        start = float(video.get('start_time', 0)) - float(info['format'].get('start_time', 0))
        end_ms = (start + float(duration))*1000
    else:
        end_ms = float(info['format']['duration'])*1000
    if not 0 <= at_ms < end_ms:
        raise ValueError(f'Mốc {at_ms} ms nằm ngoài luồng hình của {source.name}. Chọn mốc trước {end_ms:g} ms.')
    with TemporaryDirectory(prefix='avatar-frame-',dir=target.parent) as temp:
        staged = Path(temp)/target.name
        ff('-ss',f'{at_ms/1000:.3f}','-i',source,'-map',f'0:{video["index"]}',
           '-frames:v',1,'-update',1,staged)
        if not staged.is_file() or staged.stat().st_size == 0:
            raise ValueError(f'Không có frame ở mốc {at_ms} ms trong {source.name}. Thử mốc sớm hơn.')
        staged.replace(target)


def measure_audio(path, *, filters='anull'):
    result = subprocess.run(['ffmpeg','-nostdin','-hide_banner','-i',str(path),'-map','0:a:0',
                             '-af',f'{filters},ebur128=peak=true','-f','null','-'],
                            capture_output=True,text=True,check=True)
    summary = result.stderr.rsplit('Summary:',1)[-1]
    loudness = re.search(r'I:\s+(-?[\d.]+) LUFS',summary)
    peak = re.search(r'Peak:\s+(-inf|-?[\d.]+) dBFS',summary)
    if not loudness or not peak:
        raise ValueError(f'Không đo được loudness hoặc peak của {path.name}.')
    return dict(loudness_lufs=float(loudness[1]), true_peak_dbtp=None if peak[1]=='-inf' else float(peak[1]))


def frames_for(ms):
    return max(1, math.ceil(ms*FPS/1000))


def segment_audio(frames, source_duration_ms=None):
    filters = [f'aresample={AUDIO_RATE}', 'aformat=sample_fmts=s16:channel_layouts=stereo']
    if source_duration_ms is not None:
        filters.append(f'atrim=end_sample={round(source_duration_ms*AUDIO_RATE/1000)}')
    return ','.join([*filters,'apad',f'atrim=end_sample={frames*SAMPLES_PER_FRAME}','asetpts=PTS-STARTPTS'])


def verify_avatar_audio(narration, source, start_ms, duration_ms, start_frame, frames):
    def pcm_hash(inputs, filters):
        return subprocess.check_output([
            'ffmpeg','-nostdin','-v','error',*map(str,inputs),'-map','0:a:0','-af',filters,
            '-c:a','pcm_s16le','-f','hash','-hash','sha256','-',
        ])

    original = pcm_hash(['-ss',f'{start_ms/1000:.3f}','-i',source],segment_audio(frames,duration_ms))
    start = start_frame*SAMPLES_PER_FRAME
    end = (start_frame+frames)*SAMPLES_PER_FRAME
    actual = pcm_hash(['-i',narration], f'atrim=start_sample={start}:end_sample={end}')
    if original != actual:
        raise ValueError(f'Đoạn tiếng ghép của {source.name} khác tiếng gốc. Dừng xuất video.')


def motion_clip(paths, scene, frame_count, output):
    import cv2
    import numpy as np

    def load(path, crop):
        pixels = cv2.imread(str(path))
        if pixels is None:
            raise ValueError(f'Không đọc được ảnh {path.name}')
        if crop:
            h,w = pixels.shape[:2]
            x,y,right,bottom = crop
            pixels = pixels[round(y*h):round(bottom*h),round(x*w):round(right*w)]
        return pixels

    images = [load(path, scene.crops[i] if scene.crops else None) for i,path in enumerate(paths)]
    background = cv2.resize(images[0], (90,160), interpolation=cv2.INTER_AREA)
    background = cv2.GaussianBlur(background, (0,0), 10)
    background = cv2.resize(background, (W,H))
    background = cv2.convertScaleAbs(background, alpha=.54, beta=23)
    split = scene.motion == 'split_screen' and len(images) == 2
    positions = [(285,920,480,850),(795,920,480,850)] if split else [(540,920,930,1160)]
    layers = []
    for image,(cx,cy,box_w,box_h) in zip(images,positions):
        h,w = image.shape[:2]
        base = min(box_w/w,box_h/h)
        width,height = round(w*base),round(h*base)
        scaled = cv2.resize(image,(width,height), interpolation=cv2.INTER_AREA if base<1 else cv2.INTER_LINEAR)
        layers.append((scaled,cx,cy,box_w,box_h))
    t = np.linspace(0,1,frame_count)
    ease = np.where(t<.5,4*t**3,1-4*(1-t)**3)
    encode = ['ffmpeg','-hide_banner','-loglevel','error','-y',
              '-f','rawvideo','-pix_fmt','bgr24','-s',f'{W}x{H}','-r',str(FPS),'-i','pipe:0',
              '-an','-c:v','libx264','-preset','veryfast','-crf','18','-pix_fmt','yuv420p',str(output)]
    cv2.setNumThreads(2)
    with subprocess.Popen(encode, stdin=subprocess.PIPE) as pipe:
        try:
            for step in ease:
                frame = background.copy()
                for layer,cx,cy,box_w,box_h in layers:
                    height,width = layer.shape[:2]
                    zoom = (1+.085*step if scene.motion=='push_in' else 1+.085*(1-step)
                            if scene.motion=='pull_out' else 1.025 if not split else 1+.025*step)
                    dx = {'pan_left':-36,'pan_right':36}.get(scene.motion,0)*(2*step-1)
                    dy = {'pan_up':-48,'pan_down':48}.get(scene.motion,0)*(2*step-1)
                    dx += (.5-scene.focus[0])*width*(zoom-1)
                    dy += (.5-scene.focus[1])*height*(zoom-1)
                    rw,rh = round(width*zoom)+2,round(height*zoom)+2
                    x = min(W-rw,max(0,round(cx-rw/2+dx)))
                    y = min(H-rh,max(0,round(cy-rh/2+dy)))
                    if split:
                        rw = min(rw, 510)
                    transform = np.float32([[zoom,0,cx-rw/2+dx-x+rw/2-width*zoom/2],
                                             [0,zoom,cy-rh/2+dy-y+rh/2-height*zoom/2]])
                    cv2.warpAffine(layer, transform, (rw,rh), dst=frame[y:y+rh,x:x+rw],
                                   flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_TRANSPARENT)
                pipe.stdin.write(frame.tobytes())
        finally:
            pipe.stdin.close()
        if pipe.wait():
            raise RuntimeError('FFmpeg không encode được cảnh ảnh.')


def normalize_clip(source, target, frames, start_ms, duration_ms):
    filters = (f'trim=duration={duration_ms/1000:.3f},setpts=PTS-STARTPTS,'
               'scale=1080:1920:force_original_aspect_ratio=decrease:force_divisible_by=2,'
               'pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,tpad=stop_mode=clone:stop=-1')
    ff('-ss',f'{start_ms/1000:.3f}','-i',source,'-an','-vf',
       filters,
       '-frames:v',frames,'-c:v','libx264','-preset','veryfast','-crf',18,'-pix_fmt','yuv420p',target)


def prepare_mix(work, narration, dialogue_sections, music, duration):
    voice = work/'voice-master.wav'
    filters, pads = [], []
    levels = {}
    for section, start, frames in dialogue_sections:
        a, b = start*SAMPLES_PER_FRAME, (start+frames)*SAMPLES_PER_FRAME
        trim = f'atrim=start_sample={a}:end_sample={b}'
        measured = measure_audio(narration, filters=f'{trim},apad=whole_dur=0.4')
        if measured['true_peak_dbtp'] is None or measured['loudness_lufs'] <= -65:
            raise ValueError(f'Không đủ tín hiệu giọng nói để cân âm đoạn {section}.')
        gain = min(24, VOICE_LUFS-measured['loudness_lufs'])
        levels[section] = dict(source_lufs=measured['loudness_lufs'], gain_db=round(gain,2))
        pad = f'[{section}]'
        filters.append(f'[0:a]{trim},asetpts=PTS-STARTPTS,volume={gain:.3f}dB{pad}')
        pads.append(pad)
    filters.append(''.join(pads)+f'concat=n={len(pads)}:v=0:a=1,'
                   'alimiter=limit=0.72:attack=5:release=65:level=0:latency=1[voice]')
    ff('-i',narration,'-filter_complex',';'.join(filters),'-map','[voice]','-c:a','pcm_f32le',voice)
    report = dict(target_lufs=FINAL_LUFS, dialogue_sections=levels,
                  dialogue_mix_lufs=measure_audio(voice)['loudness_lufs'])
    if not music:
        return voice, report

    bed = work/'music-loop.wav'
    ducked = work/'music-ducked.wav'
    mix = work/'audio-mix.wav'
    ff('-stream_loop','-1','-t',f'{duration:.6f}','-i',music,'-map','0:a:0',
       '-ar',AUDIO_RATE,'-ac',2,'-c:a','pcm_f32le',bed)
    music_levels = measure_audio(bed)
    if music_levels['true_peak_dbtp'] is None or music_levels['loudness_lufs'] <= -65:
        raise ValueError(f'Không đủ tín hiệu âm thanh trong nhạc nền {music.name}.')
    gain = min(24, MUSIC_LUFS-music_levels['loudness_lufs'])
    tail = min(.25,duration/2)
    ff('-i',bed,'-i',voice,'-filter_complex',
       f'[0:a]volume={gain:.3f}dB,afade=d={tail:.3f},'
       f'afade=t=out:st={duration-tail:.6f}:d={tail:.3f}[bed];'
       '[bed][1:a]sidechaincompress=threshold=0.035:ratio=2:attack=18:release=260:mix=0.40[duck]',
       '-map','[duck]','-c:a','pcm_f32le',ducked)
    ff('-i',voice,'-i',ducked,'-filter_complex','[0:a][1:a]amix=inputs=2:duration=first:normalize=0[mix]',
       '-map','[mix]','-c:a','pcm_f32le',mix)
    report['music_mix'] = dict(source_lufs=music_levels['loudness_lufs'], gain_db=round(gain,2),
                               ducked_lufs=measure_audio(ducked)['loudness_lufs'])
    return mix, report


def mastering_filter(mix):
    settings = f'loudnorm=I={FINAL_LUFS}:TP=-1.8:LRA=7'
    result = subprocess.run(['ffmpeg','-nostdin','-hide_banner','-i',str(mix),
                             '-af',f'{settings}:print_format=json','-f','null','-'],
                            capture_output=True,text=True,check=True)
    measured = json.loads(result.stderr[result.stderr.rfind('{'):result.stderr.rfind('}')+1])
    stats = ':'.join(f'measured_{key}={measured["input_"+key]}'
                     for key in ('i','tp','lra','thresh'))
    return f'{settings}:{stats}:offset={measured["target_offset"]}:linear=true,aresample={AUDIO_RATE}'


def assemble(work, clips, audio, duration, subtitle, music, final, dialogue_sections):
    with (work/'concat.txt').open('w',encoding='utf-8') as out:
        for clip in clips:
            out.write(f"file '{clip.name}'\n")
    ff('-f','concat','-safe',1,'-i','concat.txt','-c','copy','video.mp4',cwd=work)
    mix, report = prepare_mix(work,audio,dialogue_sections,music,duration)
    ff('-i','video.mp4','-i',mix,'-map','0:v:0','-map','1:a:0',
       '-vf',f'ass={subtitle}','-af',mastering_filter(mix),
       '-c:v','libx264','-preset','veryfast','-crf',18,'-pix_fmt','yuv420p',
       '-c:a','aac','-b:a','192k','-ar',AUDIO_RATE,'-t',f'{duration:.6f}','-movflags','+faststart',final,cwd=work)
    return report
