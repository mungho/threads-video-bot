# Chạy bot hằng ngày miễn phí bằng GitHub Actions

Repo này là bản sao của [dangkhaiIT/ThreadsVideoMakerBot](https://github.com/dangkhaiIT/ThreadsVideoMakerBot) (nhánh `feat/deploy-ready`), thêm phần chạy tự động trên GitHub Actions. Repo công khai nên GitHub cho chạy miễn phí, không giới hạn phút.

## Lịch chạy (giờ Việt Nam)
- **19:00**: bot quét Threads theo chủ đề và gửi danh sách bài qua Telegram, mỗi bài có nút **🎬 Tạo Video & Gửi về đây**.
- **19:30 → 23:00, mỗi 30 phút**: kiểm tra xem bạn đã bấm chưa. Có thì dựng video và gửi file `.mp4` về Telegram. Lượt không có việc gì chỉ chạy vài giây.
- Bấm ngoài khung giờ này thì lượt kiểm tra tiếp theo sẽ dựng (Telegram giữ lượt bấm 24 giờ). GitHub có thể chạy trễ giờ hẹn vài phút đến vài chục phút.

## Cài đặt một lần
1. Vào **Settings → Secrets and variables → Actions → New repository secret**, thêm:
   - `TELEGRAM_BOT_TOKEN`: token bot lấy từ @BotFather.
   - `TELEGRAM_CHAT_ID`: chat ID của bạn (nhắn cho @userinfobot để biết). Chỉ chat ID này dùng được bot.
   - Không bắt buộc: `GEMINI_API_KEY` (AI sửa chính tả), `PEXELS_API_KEY` (video nền dự phòng nếu YouTube chặn).
2. Không bắt buộc, ở tab **Variables**: `BOT_TOPIC` (all, tam_su, tinh_yeu, cong_so, tai_chinh, gen_z, goc_nhin), `BOT_SCHEDULE_TIME` (mặc định 19:00), `BOT_LIST_LIMIT` (số bài trong danh sách, mặc định 6), `BOT_VOICE` (vi-VN-HoaiMyNeural hoặc vi-VN-NamMinhNeural), `BOT_THEME` (light/dark), `BOT_BG_PRESET`, `BOT_MUSIC`.
   Nếu đổi `BOT_SCHEDULE_TIME` thì sửa cả dòng `cron` trong `.github/workflows/daily-bot.yml` (giờ UTC = giờ VN − 7).
3. Mở bot trên Telegram và nhắn `/start` một lần.

## Chạy thử
- **Actions → Chạy thử (quét Threads + dựng 1 video) → Run workflow**: không cần secret, video nằm trong mục *Artifacts* của lượt chạy.
- **Actions → Bot hằng ngày (Telegram) → Run workflow**: chạy bot ngay 4 phút (gửi danh sách nếu hôm nay chưa gửi, và dựng bài bạn vừa bấm).

## Bảo mật
- Token chỉ nằm trong Secrets. GitHub tự che giá trị secret trong nhật ký.
- Trạng thái bot (bài đã làm, lượt bấm) lưu trong Actions cache, không đẩy lên repo.
- Bot chỉ trả lời chat ID của bạn (`telegram_public_mode` tắt).
- Không cần cookie Threads, không tự đăng lên TikTok/YouTube/Facebook.
