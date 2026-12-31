import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .inputs import PROMO


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Evidence(Strict):
    source_id: str
    quote: str = Field(min_length=1, max_length=500)


class Scene(Strict):
    speech: str = Field(min_length=1)
    assets: list[str] = Field(min_length=1, max_length=2)
    evidence: list[Evidence] = Field(default_factory=list, max_length=6)
    motion: Literal['push_in', 'pull_out', 'pan_up', 'pan_down', 'pan_left', 'pan_right', 'split_screen', 'static'] = 'push_in'
    focus: tuple[float, float] = (.5, .5)
    crops: list[tuple[float, float, float, float]] = Field(
        default_factory=list, max_length=2,
        description='Mỗi crop là [x_trái, y_trên, x_phải, y_dưới] với 0 ≤ trái < phải ≤ 1 và 0 ≤ trên < dưới ≤ 1.',
    )


class AvatarPrompt(Strict):
    prompt_en: str = Field(min_length=1, max_length=2400)
    prompt_vi: str = Field(min_length=1, max_length=2400)
    reference_asset_id: str | None = None
    use_intro_frame: bool = False


class Storyboard(Strict):
    product_id: str
    hook: str = Field(max_length=100)
    intro_speech: str = ''
    outro_speech: str = ''
    intro_video_prompt: AvatarPrompt | None = None
    outro_video_prompt: AvatarPrompt | None = None
    scenes: list[Scene] = Field(min_length=1)


def validate(story, manifest):
    if story.product_id != manifest['product_id']:
        raise ValueError('Storyboard thuộc sản phẩm khác.')
    sources = {i['id']: i['text'] for i in manifest['sources']}
    assets = {i['id']: i for i in manifest['assets']}
    for prompt in (story.intro_video_prompt, story.outro_video_prompt):
        if prompt and prompt.reference_asset_id is not None:
            reference = assets.get(prompt.reference_asset_id)
            if not reference or reference.get('role') != 'product':
                raise ValueError('Ảnh tham chiếu avatar phải là mã ảnh sản phẩm trong job.')
    normalize = lambda s: ' '.join(s.casefold().split())
    for scene in story.scenes:
        if set(scene.assets) - assets.keys():
            raise ValueError('Storyboard tham chiếu ảnh không tồn tại.')
        if not all(0 <= x <= 1 for x in scene.focus):
            raise ValueError('Điểm lấy nét ngoài ảnh.')
        if scene.crops and len(scene.crops) != len(scene.assets):
            raise ValueError('Mỗi ảnh cần một crop tương ứng.')
        for x1, y1, x2, y2 in scene.crops:
            if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
                raise ValueError('Crop ngoài ảnh.')
        for evidence in scene.evidence:
            if normalize(evidence.quote) not in normalize(sources.get(evidence.source_id, '')):
                raise ValueError('Trích dẫn không khớp nguồn.')
    text = ' '.join([story.hook, story.intro_speech, story.outro_speech, *(s.speech for s in story.scenes)])
    if PROMO.search(text) or re.search(r'100%|tốt nhất|mình đã (dùng|mua|thử)|chữa khỏi', text, re.I):
        raise ValueError('Storyboard chứa cam kết hoặc trải nghiệm cần loại bỏ.')
    # Visual-only claims are checked by the approver against the attached image.
    return story
