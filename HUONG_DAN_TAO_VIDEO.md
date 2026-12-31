# Tạo video sau khi đã tải sản phẩm

Chạy các lệnh sau từ thư mục TikAff trên Mac. Mỗi lần dựng xử lý một sản phẩm. Dùng ID từ `metadata.json` hoặc đường dẫn đầy đủ đến thư mục sản phẩm.

Nếu cần tải thêm một sản phẩm, mở sẵn tab sản phẩm trong Chrome rồi chạy `python main.py --product 1735932616222541542`. Bạn có thể dùng cùng ID ở các lệnh Video Studio bên dưới. Để tải theo danh sách, ghi mỗi URL TikTok Shop hoặc Product ID trên một dòng trong `products.txt`, rồi chạy `python main.py --file products.txt`.

## 1. Kiểm tra dữ liệu và môi trường

Lệnh tải mặc định ghi vào `output/`. Nếu bạn đã tự đặt tên thư mục là `.output/`, hãy dùng đúng đường dẫn đó ở bước 2. Mỗi thư mục sản phẩm phải có `metadata.json` và các ảnh được file này tham chiếu trong `images/`. Giữ cả `description.txt` nếu có. Với sản phẩm đã tải từ TikAff, tool ưu tiên `title` và `description` trong metadata. Phần ảnh mô tả vẫn được OCR khi trường `description` trống.

```bash
cd ~/Desktop/TikAff
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-video.txt
python main.py video doctor
```

Cài dependencies một lần. Máy cần `ffmpeg`, `ffprobe`, `tesseract` và FFmpeg có filter `ass`. Nếu `doctor` báo thiếu dữ liệu OCR, lấy `vie.traineddata` từ [kho dữ liệu Tesseract](https://github.com/tesseract-ocr/tessdata_fast/blob/main/vie.traineddata) và đặt vào `assets/tessdata/`. Lệnh `doctor` chấp nhận thư viện avatar rỗng vì có thể dựng preview chỉ từ ảnh.

## 2. Chuẩn bị một sản phẩm

Khi dùng thư mục `output/` mặc định, có thể chỉ truyền ID.

```bash
PRODUCT_ID=1735932616222541542
python main.py video prepare --product "$PRODUCT_ID"
```

Nếu dữ liệu nằm trong `.output/` hoặc thư mục khác, truyền đường dẫn thư mục có `metadata.json`.

```bash
python main.py video prepare --product ".output/<thu-muc-san-pham>"
```

Thay `<thu-muc-san-pham>` bằng tên thật. Sau đó dùng `product_id` từ metadata cho các lệnh còn lại. Lệnh này chạy OCR tiếng Việt, chuẩn hóa ảnh và tạo `video_jobs/<id>/ai_package/`.

| File | Dùng để làm gì |
|---|---|
| `PROMPT.txt` | Yêu cầu tạo kịch bản và chọn ảnh theo nguồn |
| `PRODUCT_DATA.json` | Tên gốc, mô tả, mã ảnh, OCR và trích dẫn |
| `OUTPUT_SCHEMA.json` | Định dạng JSON mà tool có thể nhập |
| `CONTACT_SHEET_*.jpg`, `evidence_crops/` | Xem toàn bộ ảnh theo mã và đối chiếu thông số |
| `CODEX_TASK.md` | Hướng dẫn khi muốn Codex viết storyboard từ workspace |

Giữ ảnh gốc trong thư mục sản phẩm. Tool dùng các ảnh được metadata tham chiếu. Chạy lại `prepare` nếu ảnh hoặc metadata thay đổi và duyệt lại trước khi render nếu dữ liệu đầu vào đã đổi.

## 3. Tạo storyboard và hai prompt bằng Codex

Nếu đang dùng Codex có quyền đọc workspace TikAff, chỉ cần gửi yêu cầu sau.

> Tạo storyboard và prompt intro/outro cho sản phẩm 1735932616222541542. Đọc gói ai_package trong job, xem contact sheet rồi mở ảnh gốc cần kiểm tra. Nhập storyboard bằng video import. Chờ tôi duyệt trước khi render.

Codex đọc dữ liệu tại chỗ và chỉ mở ảnh cần đối chiếu. Bạn không cần đính kèm thủ công các ảnh sản phẩm hay chuyển sang Gemini/ChatGPT để viết kịch bản.

Nếu đã cài và đăng nhập [Codex CLI](https://developers.openai.com/codex/noninteractive/), có thể tự động bước này từ Terminal.

```bash
python main.py video storyboard --product "$PRODUCT_ID"
```

Lệnh gửi các contact sheet đã lọc, tiêu đề, mô tả và danh mục bằng chứng đến Codex, rồi xác thực JSON và lưu vào `video_jobs/<id>/storyboard.json`. Công cụ có thể đọc thêm ảnh gốc trong job để kiểm tra số liệu. Hai prompt Anh–Việt được tách vào `01_input/avatar/`. Nếu đã có storyboard, chỉ thêm `--overwrite` khi muốn thay bản cũ.

Nếu bạn tự chuẩn bị JSON, vẫn có thể nhập bằng `python main.py video import --product "$PRODUCT_ID" --file ./storyboard.json`. Luôn xem lại lời, ảnh và SKU ở bước duyệt.

## 4. Thêm avatar nếu muốn có cảnh mở và kết

Khi storyboard có prompt avatar, `import` xuất bản tiếng Anh và tiếng Việt trong `video_jobs/<id>/01_input/avatar/`. Tạo intro từ ảnh nhân vật trên Flow hoặc Gemini và lưu thành `intro.mp4` trong thư mục này. Chọn clip dọc với thời lượng đủ để nói trọn nội dung.

Sau khi chọn intro, trích khung hình bối cảnh để dùng cho outro.

```bash
python main.py video avatar-reference --product "$PRODUCT_ID" --at-ms 900
```

Chọn `--at-ms` ở đoạn nhân vật đang nhìn máy quay, môi khép và tư thế ổn định. Tạo một lượt video mới với `outro_start_frame.png` làm khung hình đầu và dùng một trong hai bản prompt outro đã xuất. Prompt đặt câu thoại tiếng Việt duy nhất ở đầu. Ảnh PNG giữ diện mạo và bố cục của intro. Nghe lại câu kết trước khi lưu clip mới thành `outro.mp4`. Nếu dùng `outro.txt`, cập nhật file này theo lời thật trong clip mới. File này chỉ cung cấp lời tham chiếu cho phụ đề. Khi có Whisper cục bộ, `approve --final` hiển thị thêm lời máy nghe được để đối chiếu với câu kết trong storyboard.

Tool chỉ lấy intro và outro của job hiện tại. Preview vẫn dùng được ảnh sản phẩm và giọng đọc nếu job chưa có đủ cặp clip.

- Mặc định tool giữ tiếng gốc của hai clip. Khi có Whisper cục bộ, tool căn phụ đề theo lời thực tế và cắt khoảng im lặng ở điểm nối. Outro phát đến hết đoạn clip đã duyệt. Nếu có chữ nhận nhầm, sửa bằng `intro.txt` hoặc `outro.txt` cùng thư mục, ghi đúng lời thực tế.
- Với clip dài, có thể chọn một đoạn trọn câu bằng `start_ms` và `end_ms` trong catalog của job. Xem mẫu bên dưới. Mốc thời gian tính từ đầu clip gốc.
- Với clip chỉ có cử chỉ, đặt `use_original_audio` là `false` và chuẩn bị lời nói tương ứng trong `intro_speech` hoặc `outro_speech`. Khi đó tool tạo lời Hoài My cho đoạn đó. Chỉ dùng với clip không mấp máy môi theo thoại.
- Nếu muốn thêm nhạc nền, đặt một file bạn có quyền sử dụng trong `video_jobs/<id>/01_input/music/`. Cả preview và final đều dựng được khi thư mục nhạc trống.
- Renderer cân mức giọng của intro, thân bài và outro theo độ to đo được. Nhạc nền hạ nhẹ khi có lời. MP4 đặt mục tiêu −14 LUFS, rồi kiểm tra lại loudness và true peak sau khi mã hóa. Xem `audio_mix` trong `quality_report.json` để biết mức từng phần.

```json
{
  "clips": [
    {
      "file": "intro.mp4",
      "use_original_audio": true,
      "start_ms": 625,
      "end_ms": 4375
    }
  ]
}
```

Lưu ví dụ tùy chỉnh này ở `video_jobs/<id>/01_input/avatar/catalog.json`. Chọn mốc dựa trên chính clip của bạn. Nếu file đã có catalog, thêm hoặc sửa mục tương ứng và giữ các mục khác.

## 5. Duyệt và dựng bản xem thử

Sau khi đã nhập kịch bản và đặt clip nếu có, chạy hai lệnh.

```bash
python main.py video approve --product "$PRODUCT_ID" --preview
python main.py video render --product "$PRODUCT_ID" --preview --voice edge
```

Lệnh `approve` in lời thoại toàn video theo thứ tự, kèm clip và ảnh tương ứng. Bản đọc dễ xem cũng nằm trong `video_jobs/<id>/review-preview.md` hoặc `review-final.md`. Với clip giữ tiếng gốc, hãy nghe clip và so với lời tham chiếu hiển thị. Kiểm tra xong rồi nhập `DUYET`. Lệnh render với `--voice edge` dùng Hoài My cho thân bài, gửi lời đã duyệt đến Edge TTS qua Internet và không yêu cầu API key. Giọng mặc định của job mới cũng là Hoài My. Lời của intro và outro dùng audio gốc nếu catalog đã chọn như vậy.

Nếu muốn dùng giọng tái tạo từ intro, cài thêm `python -m pip install -r requirements-avatar-voice.txt` và thay `--voice edge` bằng `--voice avatar`. Cần cặp avatar có thoại gốc, mô hình VieNeu và Whisper cục bộ. Cài Whisper chung tại `.tools/whisper/` theo README rồi chạy `python main.py video doctor` để kiểm tra. Việc tổng hợp giọng chạy trên máy, có thể đặt `HF_HUB_OFFLINE=1` khi đã tải đủ tệp mô hình.

MP4 nằm ở `exports/<id>/vNNN/preview.mp4`. Cùng thư mục có `cover.jpg`, `subtitles.srt`, `subtitles.vtt`, `subtitles.ass`, voice thân bài, `narration.wav` cho toàn video, timeline và báo cáo kiểm tra. Mỗi lần render thành công được lưu thành phiên bản riêng. Xem `quality_report.json` để biết thời lượng thân bài và các mã ảnh dùng trong video.

## 6. Xuất bản final

Khi đã có đủ cặp avatar và lời được duyệt, chạy ở chế độ final. Nhạc nền tùy chọn.

```bash
python main.py video approve --product "$PRODUCT_ID" --final
python main.py video render --product "$PRODUCT_ID" --final --voice edge
```

Nếu đã ưng giọng đọc ở một preview và kịch bản giữ nguyên, có thể dùng lại bản đọc đó.

```bash
python main.py video render --product "$PRODUCT_ID" --final \
  --reuse-voice-from "exports/$PRODUCT_ID/vNNN"
```

Thay `vNNN` bằng phiên bản đã xem và vẫn cần chạy `approve --final` trước. Kết quả là `exports/<id>/vNNN/final.mp4`. Video dọc 1080 × 1920, 30 FPS. Thân bài dài theo lời đọc, phụ đề avatar đặt ở khoảng 78% chiều cao khung hình. Hook xuất hiện ở cảnh sản phẩm đầu tiên nếu không lặp lời intro hoặc lời mở đầu thân bài. Đặt `"hook": ""` trong storyboard nếu chỉ muốn hiển thị phụ đề.

## Khi cần sửa hoặc chạy lại

| Tình huống | Cách xử lý |
|---|---|
| Không tìm thấy sản phẩm theo ID | Dùng `prepare --product` với đường dẫn thật, đặc biệt khi dùng `.output/` |
| Thiếu hoặc sai thông tin | Sửa JSON, đối chiếu ảnh gốc, chạy `import` rồi `approve` lại |
| Thay intro/outro hoặc đổi mốc cắt | Cập nhật clip/catalog rồi `approve` lại |
| Final báo thiếu avatar | Đặt đủ cặp clip và duyệt lại, hoặc dựng `--preview` trước |
| Edge TTS lỗi mạng | Kiểm tra Internet rồi chạy lại `render`; tool tái sử dụng bản giọng đã lưu nếu còn hợp lệ |
| Muốn giữ nguyên giọng của bản cũ | Dùng `--reuse-voice-from` với export cùng sản phẩm và lời giữa giống nhau |
