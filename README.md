# TikAff

TikAff tải dữ liệu TikTok Shop và dựng video sản phẩm qua CLI. Dự án đã được kiểm thử với Python 3.12 trên macOS.

## Cài đặt

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Dùng tab trong Chrome chính trên macOS

Mặc định tool chỉ đọc tab sản phẩm đã mở thủ công trong Google Chrome chính. Tool không mở tab mới, không tải lại trang và không điều hướng URL. Dùng phiên của cửa sổ Chrome trước cùng. Nếu có nhiều cửa sổ/profile Chrome, đưa cửa sổ muốn dùng lên trước. Chờ trang sản phẩm tải xong rồi mới chạy tool.

Mở Chrome từ biểu tượng ứng dụng. Bật **View → Developer → Allow JavaScript from Apple Events** để cho phép đọc nội dung tab. macOS có thể yêu cầu cho Terminal/Codex điều khiển Chrome trong **System Settings → Privacy & Security → Automation**. Tool sẽ báo lỗi cụ thể nếu thiếu quyền.

```bash
python main.py --product 1735932616222541542
python main.py --url 'https://www.tiktok.com/view/product/1735932616222541542'
python main.py --file products.txt --workers 5 --output output
python main.py
```

Khi không truyền `--product`, `--url` hoặc `--file`, tool đọc tab sản phẩm đang chọn. `--product ID` tìm tab theo mã sản phẩm và có thể lặp để tải nhiều sản phẩm. `--url` tìm tab đã mở có cùng product ID. `--file products.txt` xử lý tuần tự các tab sản phẩm tương ứng đã mở trong cửa sổ đó. Khi có nhiều tab cùng ID, ưu tiên tab đang chọn. Link chưa mở được ghi lỗi và bỏ qua, không tự truy cập. Link rút gọn cần mở thủ công trước, sau đó dùng URL sản phẩm cuối cùng. File mỗi dòng một URL hoặc Product ID, bỏ qua dòng trống và dòng bắt đầu bằng `#`. Có thể lặp `--url` và kết hợp `--file`. Trong chế độ Playwright, không có tham số đầu vào thì vẫn đọc `products.txt`.

Chế độ `--browser current-chrome` là mặc định và luôn hiển thị tab. Tool dùng Apple Events, không bật remote debugging và không đọc file cookie của profile. Đăng nhập vẫn được Chrome giữ theo cách thông thường. Các tab sản phẩm và Chrome được giữ nguyên sau khi hoàn tất. Tool có thể cuộn trang và mở phần mô tả để kích hoạt lazy loading, vì vậy trang vẫn có thể tải thêm tài nguyên.

Nếu CAPTCHA hoặc đăng nhập chưa hoàn tất, tool ghi lỗi để bạn xử lý thủ công trước khi chạy lại. Chế độ đọc tab không mở trang đăng nhập hoặc tự thử lại xác minh. Việc dùng Chrome chính không bảo đảm TikTok sẽ bỏ CAPTCHA hoặc mọi giới hạn truy cập.

Ảnh được tải bằng HTTP từ URL CDN mà trang cung cấp. Cookie Chrome không được xuất sang HTTP client, nên ảnh yêu cầu cookie riêng có thể tải lỗi và được ghi trong metadata. `--diagnostics` ở chế độ này chỉ thông báo giới hạn, không ghi được request mạng của Chrome. Các log mạng cũ không phản ánh lần chạy bằng Apple Events. `--channel`, `--profile` và `--headed` chỉ có tác dụng với chế độ Playwright. `--cookies` cần chế độ Playwright.

## Chế độ Playwright tùy chọn

Chế độ này mở trình duyệt và profile riêng.

```bash
python main.py --browser playwright --channel chrome --headed --diagnostics --url 'https://www.tiktok.com/view/product/1735932616222541542'
```

Mặc định profile Playwright là `.browser-profile-chrome/`. Có thể dùng `--profile PATH`, `--cookies FILE`, `--login`. Cookie nhận mảng cookie Playwright hoặc storage state có trường `cookies`. Chỉ nạp cookie một lần mỗi phiên chạy. Không dùng profile cá nhân mặc định của Chrome cho Playwright. Đóng phiên tool cũ trước khi mở lại cùng profile.

Nếu cần Chromium, cài `python -m playwright install chromium` và dùng `--browser playwright --channel chromium --profile .browser-profile/`. Playwright được giới hạn dưới 1.59 để tương thích macOS 13 hiện tại.

Khi Google báo trình duyệt không an toàn, Google có thể từ chối đăng nhập do trình duyệt đang được phần mềm tự động điều khiển. Xem https://support.google.com/accounts/answer/7675428 . Không bảo đảm đổi browser channel sẽ giải quyết lỗi này.

## Kết quả và chạy lại

Lưu trong `output/<id>_<ten_khong_dau>/`, gồm `images/`, `description.txt` UTF-8 và `metadata.json`. Metadata lưu tên, giá/thông tin cơ bản nếu có, mô tả, URL ảnh, file, kích thước và trạng thái. Không OCR nội dung ảnh mô tả.

Các trạng thái gồm `success`, `partial`, `failed`, `skipped`. Chạy lại bỏ qua sản phẩm hoàn thành còn đủ file. Với kết quả thiếu hoặc lỗi, ảnh đã lưu hợp lệ được dùng lại theo URL, chỉ tải ảnh còn thiếu/hỏng. Mỗi sản phẩm được đọc tối đa một lần trong một lô, kể cả khi nhiều URL có cùng ID. `--force` bỏ cache để đọc lại/tải lại, nhưng ở chế độ Chrome chính vẫn không điều hướng hay tải lại trang. Ảnh cũ không còn được metadata tham chiếu có thể vẫn tồn tại. Dùng metadata để xác định kết quả hiện tại.

Ảnh lấy từ vùng sản phẩm, thư viện ảnh, mô tả, JSON-LD và Open Graph. Lọc ảnh nhỏ, avatar và vùng đánh giá/đề xuất. Loại trùng theo URL và SHA-256, retry tối đa 3 lần sau lần tải đầu tiên. Mỗi sản phẩm cuộn tối đa 60 giây. Sản phẩm xử lý tuần tự, ảnh tải song song.

`logs/run.log` chứa tiến độ, `logs/errors.jsonl` chứa lỗi từng link. Query chia sẻ được loại khỏi URL trong log. URL ảnh trong metadata có thể chứa token CDN. Không chia sẻ cookie hoặc profile.

Trong Playwright, `--diagnostics` ghi `logs/network.jsonl`, gồm thời gian UTC, hostname, loại tài nguyên, phương thức, mã HTTP và lỗi mạng. Với request xác minh XHR/fetch đến TikTok, chỉ lưu các trường mã lỗi và thông báo ngắn trong `application_result`, có lọc URL và chuỗi token dài. Không lưu toàn bộ request/response hoặc đáp án CAPTCHA. HTTP 200 không chứng minh CAPTCHA được chấp nhận.

CLI trả 0 khi hoàn thành, 1 nếu có kết quả thiếu/thất bại, 2 khi lỗi cấu hình/khởi chạy và 130 khi Ctrl-C. Link lỗi thông thường không chặn các link còn lại. Riêng `unusual_activity` làm dừng toàn bộ lô ngay khi được phát hiện, giữ nguyên kết quả cũ và ghi số link chưa xử lý. Tool không tự thử lại sản phẩm bị chặn hoặc suy đoán thời điểm hết giới hạn. Giao diện TikTok thay đổi có thể làm thiếu dữ liệu. `og_info` chỉ dùng dự phòng và không được coi là nội dung trang đầy đủ.

## Kiểm thử

```bash
pip install pytest
python -m pytest -q
```

Kiểm thử dùng trang/HTTP giả lập để kiểm tra trích xuất, lazy loading, retry, loại ảnh trùng, tiếp tục lô sau lỗi, giữ profile Playwright, lọc log nhạy cảm chọn tiến trình Chrome chính, đọc tab có sẵn, cache và dừng lô khi bị chặn. `pytest.ini` tắt capture để tránh lỗi native readline trong Python Conda trên máy này. Kiểm thử trình duyệt dùng Chrome đã cài. Cần quyền Apple Events để thử toàn bộ luồng Chrome chính thực tế.

## Video Studio qua CLI

Xem [hướng dẫn từ thư mục ảnh đã tải đến MP4](HUONG_DAN_TAO_VIDEO.md) để chạy quy trình đầy đủ.

Cài thêm dependencies bằng `python -m pip install -r requirements-video.txt`. Cần FFmpeg có libass, FFprobe và Tesseract. Đặt dữ liệu tiếng Việt chính thức từ [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast/blob/main/vie.traineddata) vào `assets/tessdata/vie.traineddata`. Lệnh `python main.py video doctor` kiểm tra môi trường local.

```bash
python main.py video prepare --product 1735932616222541542
python main.py video sample --product 1735932616222541542
python main.py video approve --product 1735932616222541542 --preview
python main.py video render --product 1735932616222541542 --preview
```

Lệnh `sample` dành cho kịch bản kệ gia vị đã duyệt. Với sản phẩm khác, dùng `prepare --product PATH`, `prepare --images DIR --description FILE`, hoặc `prepare --input FILE`. JSON đầu vào chứa `product_id`, `title`, `description` và `images`. Mỗi ảnh là đường dẫn tương đối, URL HTTP(S), hoặc đối tượng có `source` và `role` là `product` hay `description`.

Gói `video_jobs/<id>/ai_package/` gồm prompt, JSON Schema, dữ liệu sản phẩm và ảnh ghép. Để tạo và nhập trực tiếp bằng Codex CLI đã đăng nhập, dùng `python main.py video storyboard --product ID`. Hoặc nhờ Codex đang mở workspace đọc `CODEX_TASK.md` và nhập bản nháp. Nếu có sẵn JSON kịch bản, dùng `video import --product ID --file storyboard.json`. Xem storyboard, đối chiếu câu thoại với ảnh gốc, sau đó duyệt và render. Edge TTS gửi lời đã duyệt để tạo giọng Hoài My và lưu cache local. Render đọc ảnh trên máy.

Bản final dùng `--final` ở cả hai lệnh `approve` và `render`. Mỗi sản phẩm lưu cặp `intro.mp4` và `outro.mp4` trong `video_jobs/<id>/01_input/avatar/`. Nếu muốn thêm nhạc nền, đặt một file có quyền sử dụng trong `video_jobs/<id>/01_input/music/`. Preview có thể chạy khi thiếu cặp clip.

MP4, ảnh bìa, phụ đề SRT/VTT/ASS và báo cáo nằm trong `exports/<id>/vNNN/`. Kết quả ghi nguồn timestamp để phân biệt mốc Edge TTS và mốc ước lượng.

### Avatar theo từng sản phẩm

`PROMPT.txt` yêu cầu hai trường `intro_video_prompt` và `outro_video_prompt`. Mỗi trường có `prompt_en`, `prompt_vi` và `reference_asset_id` tùy chọn. Mã tham chiếu phải là ảnh sản phẩm trong manifest. Lệnh `video import` hoặc `video sample` xuất prompt thành các file TXT và JSON tại `video_jobs/<id>/01_input/avatar/`. Storyboard cũ vẫn import được.

Dán prompt vào [Google Flow](https://support.google.com/flow/answer/16353334?hl=en), chọn khung dọc nếu có và thêm ảnh nhân vật của bạn. Nếu JSON gợi ý mã ảnh sản phẩm, lấy ảnh có mã đó trong `video_jobs/<id>/assets/` và đính kèm khi cần. Giữ toàn bộ clip hoặc tự chọn đoạn trọn câu trong catalog. Đặt clip đã kiểm tra vào `video_jobs/<id>/01_input/avatar/intro.mp4` và `outro.mp4`. Dùng `intro.txt` và `outro.txt` nếu lời thực tế khác kịch bản.

Lệnh duyệt chỉ lấy clip của job hiện tại. Preview có thể chạy với ảnh và Hoài My khi job chưa có đủ cặp clip. Nếu đặt clip sau khi duyệt, chạy lại `video approve` để kiểm tra đúng cặp mới trước khi render.

Mặc định giữ âm thanh gốc. Với clip chỉ có cử chỉ, đặt file `catalog.json` cạnh clip, ví dụ `{"clips":[{"file":"intro.mp4","use_original_audio":false}]}`. Khi đó tool đọc `intro_speech` bằng Hoài My. Cấu hình tương tự cho outro. Tool không tạo clip Veo qua API.

Clip dài có thể dùng trực tiếp với khoảng cắt trong `catalog.json`, ví dụ `{"clips":[{"file":"intro.mp4","start_ms":1100,"end_ms":3600}]}`. Hai mốc tính từ đầu clip gốc theo mili giây. Renderer cắt hình và tiếng gốc tại cùng mốc, giữ nguyên tốc độ. Transcript cần ghi lời trong đoạn được chọn.

### Dùng giọng avatar cho phần giới thiệu sản phẩm

Cài thêm `python -m pip install -r requirements-avatar-voice.txt`. VieNeu-TTS chạy bằng ONNX trên Mac Intel. Lần đầu cần tải các tệp mô hình. Khi đã có cache mô hình, dùng `HF_HUB_OFFLINE=1` để chạy không cần mạng.

```bash
HF_HUB_OFFLINE=1 python main.py video render --product 1735932616222541542 --preview --voice avatar
```

Tool lấy tiếng intro làm mẫu cho phần giữa. VieNeu tạo giọng tương tự, rồi FFmpeg chỉnh tốc độ mà giữ cao độ. Renderer cắt khoảng im lặng để nối cảnh bằng cùng mốc cho hình và tiếng. Outro phát đến hết đoạn clip đã duyệt. Tool kiểm tra trực tiếp tiếng trong bản ghép với file gốc trước khi xuất MP4. Khi có Whisper, phụ đề intro/outro lấy từ lời thực tế. Nếu Whisper nhận nhầm chữ, ghi lời chính xác vào `intro.txt` hoặc `outro.txt` để tool căn lại với audio.

Cài Whisper cục bộ cho `--voice avatar` một lần ở thư mục chung `.tools/whisper/` của dự án. Đặt bản chạy `whisper-cli` từ whisper.cpp ở đó hoặc trên `PATH`, rồi tải mô hình đa ngôn ngữ và kiểm tra:

```bash
mkdir -p .tools/whisper
curl -fL https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin -o .tools/whisper/ggml-small-q5_1.bin
python main.py video doctor
```

Giữ thư mục này khi dọn các job cũ. Tool vẫn đọc vị trí cũ `video_jobs/cache/whisper/` nếu có. Có thể chỉ định đường dẫn riêng qua `"alignment":{"exe":"...","model":"...","dtw":"small"}` trong `voice.json`. Dùng `dtw` khớp loại mô hình, hoặc bỏ trường này để dùng mốc từ thông thường của Whisper. Model và clip được xử lý trên máy. Mốc Whisper dẫn phụ đề từ thực tế, phần chưa nhận đủ được nội suy từ các từ đã căn.

Để ghi nhớ chế độ cho một sản phẩm, lưu `{"body_voice":"avatar"}` vào `video_jobs/<id>/voice.json`. Tham số `--voice` ghi đè cấu hình này cho lần chạy hiện tại.

Chế độ `avatar` điều chỉnh thân bài theo số âm tiết mỗi giây trong đoạn có thoại của intro, rồi đo lại trên audio đã xử lý. `quality_report.json` ghi tốc độ đo được của từng phần và khoảng nghỉ tại hai điểm nối. Nhịp từng câu còn phụ thuộc câu chữ và ngữ điệu của bản tổng hợp. `extra_intro_windows_ms` trong `voice.json` có thể chỉ định thêm các đoạn thoại của cùng nhân vật trong file intro, mỗi đoạn gồm hai mốc mili giây.


Để giữ bối cảnh nhất quán, chạy `python main.py video avatar-reference --product ID --at-ms 900`. Thay `900` bằng mốc nhân vật đang nhìn máy quay, môi khép và tư thế ổn định. Tạo một lượt video outro mới với `outro_start_frame.png` làm khung hình đầu và một bản prompt outro đã xuất. Tool đặt nguyên văn `outro_speech` ở đầu prompt. Nghe lại câu kết trước khi đặt clip vào job.

Để chỉ thay hình và phụ đề khi dựng lại, dùng `video render --reuse-voice-from exports/ID/vNNN` cùng với `--preview` hoặc `--final`. Bản đọc cũ phải thuộc cùng sản phẩm và khớp lời giữa đã duyệt. Hook bắt đầu tại cảnh sản phẩm đầu tiên. Phụ đề riêng cho avatar đặt ở khoảng 78% chiều cao màn hình.

### Thời lượng theo nội dung sản phẩm

Thời lượng thân bài lấy từ file giọng đọc của kịch bản đã duyệt. Lời Hoài My dùng tốc độ cố định theo giọng đã chọn trong tool. Giọng avatar có thể chỉnh nhịp theo mẫu intro. Renderer ghép phần thân thực tế với các clip mở và kết, rồi kiểm tra MP4 theo số khung hình của timeline. `quality_report.json` ghi riêng thời lượng thân bài.

Prompt ưu tiên một chi tiết đáng chú ý ở cảnh sản phẩm đầu tiên, rồi dùng ảnh tương ứng để cho thấy công dụng, khác biệt giữa các phiên bản hoặc một tiêu chí chọn mua có bằng chứng. Sản phẩm có ít dữ liệu dùng ít cảnh. Cảnh bổ sung cần giải thích thêm một ý hữu ích cho người xem. Câu kêu gọi hành động nên mời người xem xem thông số hoặc chọn phiên bản phù hợp.

Intro và outro dùng đoạn được duyệt trong clip hoặc `catalog.json`. Với tiếng gốc và Whisper cục bộ, renderer chừa một khoảng đệm ngắn quanh lời thoại. Thân bài lấy thời lượng từ giọng đọc thực tế. Khi lồng tiếng mới cho clip chỉ có cử chỉ, tool có thể giữ hình cuối cho đến khi đọc hết lời nếu bản ghi âm dài hơn hình.
