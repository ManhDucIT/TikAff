import json
import math
import subprocess
import re

W, H, FPS = 1080, 1920, 30
AUDIO_RATE = 48000
SAMPLES_PER_FRAME = AUDIO_RATE // FPS


def ff(*args, cwd=None):
    subprocess.run(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-y',*map(str,args)],
                   cwd=cwd, check=True)


def probe(path):
    return json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)]))


def milliseconds(path):
    return round(float(probe(path)['format']['duration'])*1000)


def measure_audio(path):
    result = subprocess.run(['ffmpeg','-nostdin','-hide_banner','-i',str(path),
                             '-af','ebur128=peak=true','-f','null','-'],
                            capture_output=True,text=True,check=True)
    summary = result.stderr.rsplit('Summary:',1)[-1]
    loudness = re.search(r'I:\s+(-?[\d.]+) LUFS',summary)
    peak = re.search(r'Peak:\s+(-?[\d.]+) dBFS',summary)
    if not loudness or not peak:
        raise ValueError('Không đo được loudness hoặc peak của MP4.')
    return dict(loudness_lufs=float(loudness[1]), true_peak_dbtp=float(peak[1]))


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


def assemble(work, clips, audio, duration, subtitle, music, final):
    with (work/'concat.txt').open('w',encoding='utf-8') as out:
        for clip in clips:
            out.write(f"file '{clip.name}'\n")
    ff('-f','concat','-safe',1,'-i','concat.txt','-c','copy','video.mp4',cwd=work)
    filters = '[1:a]aresample=48000,aformat=channel_layouts=stereo,apad[n]'
    inputs = ['-i','video.mp4','-i',str(audio)]
    label = '[n]'
    if music:
        inputs.extend(['-stream_loop','-1','-i',str(music.resolve())])
        filters += (';[n]asplit=2[voice][side];[2:a]aresample=48000,aformat=channel_layouts=stereo,'
                    'volume=0.10[bed];[bed][side]sidechaincompress=threshold=0.02:ratio=6[duck];'
                    '[voice][duck]amix=inputs=2:normalize=0[mix]')
        label = '[mix]'
    filters += f';{label}atrim=0:{duration:.6f},loudnorm=I=-16:TP=-1.8:LRA=7[a]'
    ff(*inputs,'-filter_complex',filters,'-map','0:v:0','-map','[a]','-vf',f'ass={subtitle}',
       '-c:v','libx264','-preset','veryfast','-crf',18,'-pix_fmt','yuv420p',
       '-c:a','aac','-b:a','192k','-ar',48000,'-t',f'{duration:.6f}','-movflags','+faststart',final,cwd=work)
