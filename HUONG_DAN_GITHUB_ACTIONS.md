# Bot tự làm video hằng ngày trên GitHub Actions (miễn phí)

Repo này là bản sao của [dangkhaiIT/ThreadsVideoMakerBot](https://github.com/dangkhaiIT/ThreadsVideoMakerBot) (nhánh `feat/deploy-ready`), thêm phần chạy tự động. Repo công khai nên GitHub cho chạy miễn phí, không giới hạn phút.

## Mỗi ngày bot làm gì (giờ Việt Nam)
1. **07:00**: quét Threads theo các chủ đề trong `bot_config.json`, bỏ bài dính chính trị, chống đối, vi phạm pháp luật, rồi chọn các bài có điểm viral cao nhất (ưu tiên mỗi chủ đề một bài).
2. Dựng 1 video cho mỗi khung giờ đăng (mặc định **11:30, 17:30, 20:30**) và gửi từng video qua Telegram, kèm nút **✅ Duyệt** / **❌ Từ chối, làm bài khác**.
3. Bấm **❌** trước giờ đăng 30 phút: bot bỏ video đó, dựng bài khác cho cùng khung giờ và gửi lại để bạn xem.
4. Bấm **✅** hoặc không bấm gì đến 30 phút trước giờ đăng: bot lên lịch đăng đúng giờ lên TikTok, YouTube Shorts, Facebook Reels qua Buffer.

Bot kiểm tra mỗi 15 phút. Lượt không có việc gì chỉ chạy vài giây.

## Làm lại video theo cách khác
Bấm **🔁 Làm lại kiểu khác** dưới video rồi chọn: bài khác cùng chủ đề, đổi nền, đổi nhạc, đổi giọng nam/nữ, ngắn hơn, bình luận khác, hoặc đổi hết.
- Bản mới có sau khoảng 5 tới 10 phút. Trong lúc đó video cũ vẫn giữ lịch, làm lại không được thì video cũ vẫn đăng.
- Làm lại nhiều lần được, thay đổi cộng dồn. Tối đa 6 lần mỗi ngày (`max_remakes_per_day` trong `bot_config.json`).
- Người duyệt cũng dùng được nút này. Video đã duyệt hoặc đã qua giờ khoá thì không làm lại được.

## Chọn chủ đề cho hôm nay
Nhắn `/chude` cho bot để bấm chọn, hoặc nhắn thẳng `/chude mèo` (nhiều từ thì cách nhau dấu phẩy). Chỉ chủ bot dùng được.
- Nhắn trước khi bot làm lô 7:00: cả lô hôm đó làm về chủ đề này.
- Nhắn sau khi lô đã làm: bot hỏi muốn thay các video đang chờ duyệt ngay hôm nay hay để ngày mai.
- Chủ đề chỉ áp dụng một ngày. Không đủ bài hay thì các khung còn lại làm chủ đề thường ngày. Bộ lọc tích cực, không chính trị, không trùng vẫn áp dụng.

## Cho người khác cùng duyệt video
1. Người đó mở bot trên Telegram và nhắn `/start`.
2. Bot hỏi bạn, bạn bấm **✅ Cho phép**. Từ đó họ nhận video và bấm ✅ / ❌ được như bạn, kể cả các video đang chờ duyệt hôm nay.
3. Ai bấm trước thì tính theo người đó, bot báo cho mọi người biết ai đã bấm.
4. Gõ `/nguoiduyet` để xem danh sách và thu lại quyền. Chỉ bạn dùng được lệnh này.

## Đổi chủ đề, giờ đăng
Sửa `bot_config.json` (hoặc nhắn Claude sửa giúp):
- `topics`: danh sách chủ đề: `tinh_yeu`, `cong_so`, `gen_z`, `tam_su`, `goc_nhin`, `tai_chinh`, `all`.
- `extra_keywords`: thêm từ khoá tuỳ ý, ví dụ `["crush", "người yêu cũ"]`.
- `publish_slots`: giờ đăng, mỗi giờ một video. `daily_time`: giờ gửi video để duyệt.
- `review_minutes`: phải từ chối trước giờ đăng bao nhiêu phút (mặc định 30).
- `platforms`: nền tảng muốn đăng. `channels`: tên hoặc ID kênh Buffer cho từng nền tảng (kênh "Đời có nhau"). Nền tảng nào để trống tên kênh thì bot không đăng lên đó, chỉ gửi Telegram.
- `unsafe_words`: thêm từ cần tránh, ngoài danh sách có sẵn trong `ci/pipeline.py`.

## Secrets cần thêm (Settings → Secrets and variables → Actions)
| Secret | Bắt buộc | Lấy ở đâu |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Có | @BotFather → /newbot |
| `TELEGRAM_CHAT_ID` | Có | Nhắn @userinfobot, lấy số Id |
| `BUFFER_API_KEY` | Để tự đăng | publish.buffer.com/settings/api → tạo API key |
| `PEXELS_API_KEY` | Không | pexels.com/api, thêm nhiều video nền miễn phí |
| `GEMINI_API_KEY` | Không | AI sửa chính tả trước khi đọc giọng |

Trên Buffer, nối sẵn các kênh TikTok, YouTube, Facebook Page cần đăng (gói miễn phí: tối đa 3 kênh, 10 bài lên lịch mỗi kênh).

## Chạy thử
- **Actions → Bot hằng ngày → Run workflow**, tick "Làm lô video hôm nay ngay".
- **Actions → Chạy thử (quét Threads + dựng 1 video)**: không cần secret, video nằm ở mục Artifacts.

## Nhạc và video nền
YouTube chặn máy chủ GitHub, nên bot dùng nhạc và video nền **Public domain / CC0** từ Wikimedia Commons, lưu trong `assets/backgrounds/` (nguồn và giấy phép ở `CREDITS.md` mỗi thư mục). Chạy **Actions → Tải nhạc và video nền** để lấy thêm.

## Bảo mật
- Token chỉ nằm trong Secrets, GitHub tự che trong nhật ký. File cấu hình chứa token bị xoá ngay sau mỗi lượt chạy.
- Trạng thái bot nằm trong Actions cache, không đẩy lên repo, không chứa token.
- Bot chỉ nghe nút bấm từ bạn và những người bạn đã cho phép. Danh sách người duyệt được mã hoá, không hiện trong nhật ký.

## Sổ video đã đăng (chống trùng)

- Danh sách nằm ở nhánh `bot-data`, file `DA_DANG.md`: https://github.com/mungho/threads-video-bot/blob/bot-data/DA_DANG.md
- Bot tự ghi: video nó làm, video bạn bỏ, và video bạn tự đăng tay lên TikTok (đọc qua Buffer).
- Trước khi dựng video, bot bỏ qua bài đã dùng, bài chép lại câu chữ, và bài kể cùng một chuyện trong 90 ngày gần nhất.
- Chỉnh độ chặt trong `bot_config.json`: `repeat_copy_score` (mặc định 0.5), `repeat_meaning_score` (0.72), `repeat_days` (90). Số điểm càng thấp thì lọc càng chặt.
