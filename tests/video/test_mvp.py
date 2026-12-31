import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest
from video_studio.audio import align
from video_studio.story import Storyboard, validate


def test_subtitle_fallback_preserves_words_and_audio_bounds():
    text = 'Kệ gia vị. Có hai tầng.'
    words, source = align(text, [], 2500)
    assert source == 'estimated_syllables'
    assert [token for token, _, _ in words] == text.split()
    assert all(0 <= a < b <= 2500 for _, a, b in words)
    assert all(left[2] <= right[1] for left, right in zip(words,words[1:]))


def test_sentence_boundaries_are_used_without_word_events():
    text = 'Kệ gia vị. Có hai tầng.'
    events = [dict(type='SentenceBoundary',text=part,offset=offset,duration=9000000)
              for part,offset in [('Kệ gia vị.',1000000),('Có hai tầng.',15000000)]]
    words, source = align(text, events, 2700)
    assert source == 'SentenceBoundary'
    assert words[0][1] == 100
    assert words[3][1] == 1500


def test_storyboard_rejects_fake_asset_and_modified_quote():
    manifest = dict(product_id='p1',assets=[dict(id='P001')],sources=[dict(id='TITLE',text='Kệ hai tầng')])
    story = Storyboard.model_validate(dict(product_id='p1',hook='Kệ hai tầng',scenes=[
        dict(speech='Kệ hai tầng',assets=['P999'],evidence=[dict(source_id='TITLE',quote='Kệ ba tầng')])]))
    with pytest.raises(ValueError,match='ảnh không tồn tại'):
        validate(story,manifest)
    story.scenes[0].assets = ['P001']
    with pytest.raises(ValueError,match='Trích dẫn'):
        validate(story,manifest)


def test_job_avatar_pair_preserves_audio_flags(tmp_path, monkeypatch):
    from video_studio import avatar
    from video_studio.inputs import write
    job = tmp_path / 'job'
    root = job / '01_input' / 'avatar'
    root.mkdir(parents=True)
    for name in ('intro.mp4', 'outro.mp4'):
        (root/name).write_bytes(b'fixture')
    (root/'intro.txt').write_text('Xin chào.', encoding='utf-8')
    write(root/'catalog.json', {'clips':[{'file':'outro.mp4','use_original_audio':False}]})
    monkeypatch.setattr(avatar.media, 'probe', lambda _: {
        'format':{'duration':'3.0'}, 'streams':[{'codec_type':'video'},{'codec_type':'audio'}]})
    story = Storyboard.model_validate(dict(product_id='p1', hook='Kệ', outro_speech='Hẹn gặp lại.',
                                           scenes=[dict(speech='Kệ',assets=['P001'])]))

    intro,outro = avatar.select(job, story)
    assert intro['source'] == outro['source'] == 'job'
    assert intro['use_original_audio'] is True
    assert intro['transcript'] == 'Xin chào.'
    assert outro['use_original_audio'] is False
    assert avatar.clip_path(job,outro) == root/'outro.mp4'


def test_avatar_skips_incomplete_job_pair(tmp_path):
    from video_studio import avatar
    root = tmp_path/'01_input'/'avatar'
    root.mkdir(parents=True)
    (root/'intro.mp4').touch()
    story = Storyboard.model_validate(dict(product_id='p1', hook='Kệ', scenes=[dict(speech='Kệ',assets=['P001'])]))
    assert avatar.select(tmp_path,story) == []


def test_avatar_reference_requires_actual_product_image():
    story = Storyboard.model_validate(dict(product_id='p1', hook='Kệ', scenes=[dict(speech='Kệ',assets=['P001'])],
        intro_video_prompt=dict(prompt_en='Vertical video',prompt_vi='Video dọc',reference_asset_id='D001')))
    manifest = dict(product_id='p1',assets=[dict(id='P001',role='product'),dict(id='D001',role='description')],sources=[])
    with pytest.raises(ValueError, match='Ảnh tham chiếu avatar'):
        validate(story,manifest)
    story.intro_video_prompt.reference_asset_id = 'P001'
    assert validate(story,manifest) is story


def test_avatar_reference_rejects_audio_only_tail_and_preserves_image(tmp_path):
    from PIL import Image
    from video_studio import media

    source, target = tmp_path/'intro.mp4', tmp_path/'outro_start_frame.png'
    media.ff('-f','lavfi','-i','color=blue:s=64x64:r=24:d=1',
             '-f','lavfi','-i','anullsrc=r=48000:d=1.04','-c:v','libx264','-c:a','aac',source)
    with pytest.raises(ValueError,match='ngoài luồng hình'):
        media.extract_reference_frame(source,target,1000)
    assert not target.exists()
    media.extract_reference_frame(source,target,900)
    with Image.open(target) as frame:
        frame.verify()
    previous = target.read_bytes()
    with pytest.raises(ValueError,match='Không có frame'):
        media.extract_reference_frame(source,target,999)
    assert target.read_bytes() == previous


def test_job_avatar_uses_approved_trim_window(tmp_path, monkeypatch):
    from video_studio import avatar
    clip = tmp_path / 'intro.mp4'
    clip.write_bytes(b'fixture')
    monkeypatch.setattr(avatar.media, 'probe', lambda path: {
        'format': {'duration': '10.026667'},
        'streams': [{'codec_type': 'video'}, {'codec_type': 'audio'}],
    })
    result = avatar.describe(clip, clip.name, 'intro', 'job', {'start_ms': 1100, 'end_ms': 3600})
    assert (result['start_ms'], result['end_ms'], result['duration_ms']) == (1100, 3600, 2500)
    with pytest.raises(ValueError, match='start_ms/end_ms'):
        avatar.describe(clip, clip.name, 'intro', 'job', {'start_ms': 10000, 'end_ms': 11000})


def test_hook_stays_outside_avatar_and_avatar_caption_uses_safe_height(tmp_path):
    import pysubs2
    from video_studio.audio import subtitles

    subtitles(tmp_path, [
        ([['Cùng', 850, 1100], ['xem', 1100, 1400]], True),
        ([['Kệ', 3750, 4000]], False),
        ([['Chào', 15400, 15800]], True),
    ], 'Kệ gia vị', hook_start=3750, hook_end=6750,
        avatar_windows=[(0,3750),(14500,18250)])
    doc = pysubs2.load(str(tmp_path/'subtitles.ass'))
    hooks = [event for event in doc.events if event.style=='Hook']
    assert [(e.start,e.end) for e in hooks] == [(3750,6750)]
    assert doc.styles['Avatar'].marginv == 422
    assert len([event for event in doc.events if event.style=='Avatar']) == 3
    assert 'Kệ gia vị' not in (tmp_path/'subtitles.srt').read_text(encoding='utf-8')


def test_every_selected_scene_image_gets_screen_time():
    from video_studio.cli import visual_shots
    from video_studio.story import Scene

    scene = Scene(speech='Hai góc nhìn của cùng sản phẩm.',assets=['P001','D005'],motion='pan_down',
                  crops=[(0,0,1,1),(.1,.2,.9,.8)])
    shots = visual_shots(scene,111)
    assert [(s.assets,frames) for s,frames in shots] == [(['P001'],55),(['D005'],56)]
    assert shots[1][0].crops == [(.1,.2,.9,.8)]
    short, frames = visual_shots(scene,40)[0]
    assert (short.assets,short.motion,frames) == (['P001','D005'],'split_screen',40)


def test_music_is_resolved_only_for_the_requested_product(tmp_path):
    from video_studio.cli import job_music
    job = tmp_path/'first'
    other = tmp_path/'second'
    for path in (job,other):
        (path/'01_input/music').mkdir(parents=True)
    own = job/'01_input/music/background.wav'
    own.touch()
    assert job_music(job) == own
    assert job_music(other) is None
    (job/'01_input/music/extra.mp3').touch()
    with pytest.raises(ValueError, match='một file nhạc nền'):
        job_music(job)


def test_codex_creates_valid_storyboard_and_exports_prompts(tmp_path, monkeypatch):
    import json
    from PIL import Image
    from video_studio import cli
    from video_studio.inputs import write
    package = tmp_path/'ai_package'
    package.mkdir()
    (package/'PROMPT.txt').write_text('Viết storyboard.', encoding='utf-8')
    write(package/'OUTPUT_SCHEMA.json',Storyboard.model_json_schema())
    Image.new('RGB',(500,500)).save(tmp_path/'P001.png')
    write(tmp_path/'manifest.json',dict(product_id='sample',title='Kệ',sources=[],
        assets=[dict(id='P001',role='product',path='P001.png',width=500,height=500,visual_candidate=True)]))
    story = dict(product_id='sample',hook='Kệ',scenes=[dict(speech='Kệ',assets=['P001'])])
    for role in ('intro','outro'):
        story[f'{role}_video_prompt'] = dict(prompt_en='Vertical shot',prompt_vi='Cảnh dọc')

    def fake_run(command, **kwargs):
        assert '--image' in command and '--skip-git-repo-check' in command
        assert 'read-only' in command
        assert 'PRODUCT_DATA.json' in kwargs['input']
        Path(command[command.index('--output-last-message')+1]).write_text(json.dumps(story))

    monkeypatch.setattr(cli.shutil,'which',lambda _: '/opt/codex')
    monkeypatch.setattr(cli.subprocess,'run',fake_run)
    cli.codex_storyboard(tmp_path)
    assert (tmp_path/'storyboard.json').is_file()
    assert (tmp_path/'01_input/avatar/outro_prompt_vi.txt').read_text().strip() == 'Cảnh dọc'
    assert not (tmp_path/'approval-final.json').exists()
    with pytest.raises(ValueError,match='đã có storyboard'):
        cli.codex_storyboard(tmp_path)


def test_avatar_approval_accepts_long_and_short_source_clips(tmp_path, monkeypatch):
    from video_studio import avatar

    folder = tmp_path/'01_input'/'avatar'
    folder.mkdir(parents=True)
    for kind in ('intro','outro'):
        (folder/f'{kind}.mp4').write_bytes(b'fixture')
    monkeypatch.setattr(avatar.media, 'probe', lambda path: {
        'format': {'duration': '10.027' if path.stem=='intro' else '0.8'},
        'streams': [{'codec_type':'video'}, {'codec_type':'audio'}],
    })
    story = Storyboard.model_validate(dict(product_id='sample',hook='Kệ',
        intro_speech='Lời thoại dài. '*35,
        scenes=[dict(speech='Đây là chi tiết. '*25,assets=['P001']) for _ in range(10)]))
    assert [c['duration_ms'] for c in avatar.select(tmp_path,story)] == [10027,800]


def test_speech_bounds_ignore_room_noise_and_isolated_click():
    import numpy as np
    from video_studio.speech import speech_bounds

    rate = 16000
    samples = np.full(rate*3,.002,dtype=np.float32)
    samples[rate//4] = .8
    samples[rate:rate*2] = .10
    assert speech_bounds(samples,rate) == (rate,rate*2)


def test_speech_anchors_keep_verified_spelling_and_pause():
    from video_studio.speech import align_text
    from video_studio.cli import group_words

    rows, ratio = align_text('Chai lọ gọn. Xem kệ.', [
        ['trai',100,250], ['lọ',250,400], ['gọn.',400,600], ['Xem',1150,1320], ['kệ.',1320,1530],
    ], 90, 1550)
    assert ratio == .8
    assert rows == [['Chai',100,250], ['lọ',250,400], ['gọn.',400,600],
                    ['Xem',1150,1320], ['kệ.',1320,1530]]
    assert [group for group,_ in group_words(rows,True)] == [rows[:3],rows[3:]]


def test_whisper_dtw_joins_subwords_with_timestamp_in_milliseconds():
    from video_studio.speech import _word_chunks

    tokens = [dict(text=text,t_dtw_start=start,t_dtw=end) for text,start,end in [
        ('[_BEG_]',-1,-1), (' Ch',12,20), ('ào',20,33), (',',33,33), (' bếp',41,61), ('[_TT_220]',-1,-1),
    ]]
    assert list(_word_chunks(tokens)) == [('Chào,',120,330), ('bếp',410,610)]


def test_avatar_audio_verification_detects_wrong_clip(tmp_path):
    import numpy as np
    import soundfile as sf
    from video_studio import media

    intro, outro, narration = [tmp_path/f'{name}.wav' for name in ('intro','outro','narration')]
    sf.write(intro, np.full(4800,.1), 48000)
    sf.write(outro, np.full(4800,.2), 48000)
    media.ff('-i', intro, '-i', outro, '-filter_complex',
             f'[0:a]{media.segment_audio(3,100)}[intro];[1:a]{media.segment_audio(3,100)}[outro];'
             '[intro][outro]concat=n=2:v=0:a=1[out]', '-map', '[out]', narration)
    media.verify_avatar_audio(narration, outro, 0, 100, 3, 3)
    with pytest.raises(ValueError, match='khác tiếng gốc'):
        media.verify_avatar_audio(narration, intro, 0, 100, 3, 3)


def test_outro_preserves_approved_end_after_caption_analysis(tmp_path, monkeypatch):
    import numpy as np
    import soundfile as sf
    from video_studio import speech

    def extract(*args):
        sf.write(args[-1], np.r_[np.zeros(8000), np.full(16000,.1), np.zeros(8000)], 16000)

    monkeypatch.setattr(speech.media,'ff',extract)
    monkeypatch.setattr(speech,'recognize',lambda *args: [['Tạm',90,400],['biệt.',400,990]])
    clip = dict(type='outro',start_ms=1000,end_ms=3000,duration_ms=2000)
    actual, rows, detail = speech.analyze_avatar(tmp_path/'outro.mp4',clip,'',tmp_path,{'dtw':'small'})
    assert actual['start_ms'] == 1410
    assert actual['end_ms'] == clip['end_ms']
    assert actual['duration_ms'] == 1590
    assert rows[-1][2] < 1100
    assert detail['source_end_ms'] == 3000


def test_outro_prompt_export_puts_exact_new_dialogue_before_visuals(tmp_path):
    from video_studio.cli import save_storyboard
    from video_studio.inputs import read

    story = Storyboard.model_validate(dict(product_id='sample',hook='Kệ',
        intro_speech='Cùng xem kệ gia vị.',outro_speech='Đo chỗ đặt kệ nhé.',
        outro_video_prompt=dict(prompt_en='Eye-level framing.',prompt_vi='Máy quay ngang tầm mắt.',
                                use_intro_frame=True),
        scenes=[dict(speech='Kệ hai tầng.',assets=['P001'])]))
    save_storyboard(tmp_path,story)
    folder = tmp_path/'01_input'/'avatar'
    exported = read(folder/'outro_prompt.json')
    for lang, description in [('vi','Máy quay ngang tầm mắt.'), ('en','Eye-level framing.')]:
        prompt = (folder/f'outro_prompt_{lang}.txt').read_text(encoding='utf-8').strip()
        assert prompt == exported[f'prompt_{lang}']
        assert prompt.splitlines()[1] == '“Đo chỗ đặt kệ nhé.”'
        assert prompt.count(story.outro_speech) == 1
        assert story.intro_speech not in prompt
        assert prompt.endswith(description)


def test_outro_review_flags_a_changed_opening_even_with_matching_ending():
    from video_studio.speech import outro_needs_listening

    expected = 'Còn chờ gì nữa, đo chỗ đặt kệ rồi chọn rinh ngay một chiếc kệ vừa bếp nhé.'
    assert outro_needs_listening(
        expected, 'Đo cho gì nữa, rồi chỗ đặt kệ, rồi chọn dinh ngay một chiếc kệ vừa bếp nhá!')
    assert not outro_needs_listening(expected, expected.replace(',', '').upper())


def test_hook_matching_ignores_punctuation_and_keeps_distinct_titles():
    from video_studio.speech import hook_repeats_dialogue

    intro = 'Chai lọ chiếm chỗ trên mặt bếp? Xem kệ gia vị này xếp chúng lên từng tầng nhé.'
    assert hook_repeats_dialogue('Chai lo chiem cho trên mat bêp? Kê gia vi nay xêp chung len tung tâng.', intro)
    assert hook_repeats_dialogue('Chai lọ chiếm chỗ trên mặt bếp?', intro)
    assert not hook_repeats_dialogue('So sánh kệ 2 và 3 tầng', intro)
    assert not hook_repeats_dialogue('Kệ gia vị', intro)


def test_empty_hook_allows_caption_only_export(tmp_path):
    import pysubs2
    from video_studio.audio import subtitles

    story = Storyboard.model_validate(dict(product_id='p1',hook='',
        scenes=[dict(speech='Xem kệ.',assets=['P001'])]))
    subtitles(tmp_path,[([['Xem',0,150],['kệ.',150,300]],False)],story.hook)
    events = pysubs2.load(str(tmp_path/'subtitles.ass'))
    assert [(event.style,event.text) for event in events] == [('Default','Xem kệ.')]


def test_whisper_works_without_job_cache(tmp_path, monkeypatch):
    from video_studio import speech

    tools = tmp_path/'.tools'/'whisper'
    tools.mkdir(parents=True)
    executable = tools/'whisper-cli'
    model = tools/'ggml-small-q5_1.bin'
    executable.touch()
    model.touch()
    monkeypatch.setattr(speech,'WHISPER_HOME',tools)
    monkeypatch.setattr(speech.shutil,'which',lambda _: None)
    settings = speech.local_aligner(None,tmp_path/'video_jobs/cache/whisper')
    assert settings['exe'] == str(executable.resolve())
    assert settings['model'] == str(model.resolve())


def test_master_levels_quiet_dialogue_and_keeps_background_audible(tmp_path):
    import numpy as np
    import soundfile as sf
    from video_studio import media

    samples = np.arange(2*media.AUDIO_RATE)/media.AUDIO_RATE
    tone = np.sin(2*np.pi*430*samples)
    narration, music = tmp_path/'speech.wav', tmp_path/'bed.wav'
    speech = np.concatenate((.018*tone,.18*tone))
    sf.write(narration,np.column_stack((speech,speech)),media.AUDIO_RATE)
    bed = .012*np.sin(2*np.pi*260*samples)
    sf.write(music,np.column_stack((bed,bed)),media.AUDIO_RATE)
    sections = [('intro',0,60),('body',60,60)]
    voice, voice_report = media.prepare_mix(tmp_path,narration,sections,None,4)
    assert 'music_mix' not in voice_report
    for start in (0,2):
        levels = media.measure_audio(voice,filters=f'atrim=start={start}:duration=2')
        assert levels['loudness_lufs'] == pytest.approx(media.VOICE_LUFS,abs=.5)
    mix, report = media.prepare_mix(tmp_path,narration,sections,music,4)
    assert -29 < report['music_mix']['ducked_lufs'] < -22
    mastered = tmp_path/'mastered.m4a'
    media.ff('-i',mix,'-af',media.mastering_filter(mix),'-c:a','aac',mastered)
    measured = media.measure_audio(mastered)
    assert measured['loudness_lufs'] == pytest.approx(media.FINAL_LUFS,abs=1)
    assert measured['true_peak_dbtp'] <= -1
