# Kết quả Project 16 · Embedded Video Stabilizer

## Kiến trúc và cấu hình thử nghiệm

Prototype thu hình từ camera IMX219 và đọc vận tốc góc từ IMU MPU6050 trên Raspberry Pi 4. Hệ thống đo bias gyro khi rig đứng yên ở đầu mỗi phiên, đưa vận tốc góc đã trừ bias từ hệ trục IMU sang hệ trục camera bằng ma trận `R_CI`, rồi tích phân quaternion theo timestamp cảm biến. Luồng thử nghiệm dùng offset +23 ms theo quy ước `t_camera = t_imu + offset`. C01 cung cấp mô hình hiệu chỉnh méo ống kính và chữ ký camera/crop.

Ở 960×540 và 30 fps, hệ thống làm mượt quỹ đạo quay trên ba trục với strength 1, lookahead 15 frame và crop 1,12×. Phép biến đổi ảnh chạy trên V3D 4.2.14.0 bằng OpenGL ES. Pi mã hóa H.264 bằng V4L2 M2M trên `/dev/video11`, đóng gói MPEG-TS và gửi UDP qua Ethernet đến laptop. Chế độ trình diễn chính hiển thị một panel STABILIZED. Chế độ hai panel đặt RAW và STABILIZED cùng frame ID cạnh nhau.

## Kết quả đo

| Lượt thử | Kết quả | Phạm vi kết luận |
| --- | --- | --- |
| Live chuyển động cuối, một panel | Camera 420 frame, Pi nộp 416 frame vào encoder, laptop giải mã đủ 416 frame H.264. TS 960×540, 30 fps, 13,867 giây. | TS bên nhận khớp từng byte với TS bên gửi. Audit continuity của MPEG-TS và giải mã toàn bộ không phát hiện lỗi. Bốn frame 196, 210, 347 và 372 bị loại trước mã hóa do pose nằm qua khoảng gián đoạn IMU, theo sổ quyết định của sender. |
| Lượt live một panel đo cadence trước đó | Laptop nhận đủ 420/420 frame, đạt 30,11 fps ở đoạn ổn định. Độ trễ P95 từ timestamp cảm biến camera đến khi Pi ghi xong vào pipe đầu vào encoder là 578 ms. | FPS và P95 trong hàng này thuộc riêng lượt 420/420. |
| So sánh offline từ lượt A camera thật | 840 frame ở 30 fps, 28 giây, 1920×576. Hai panel lấy từ cùng clip. Trình tự xem nhanh gồm pitch 0:08–0:13, yaw 0:13–0:18 và phối hợp XYZ 0:18–0:25. | Hiệu quả chống rung được đánh giá trực quan. Profile thử nghiệm được fit trên chính clip này, nên video là minh họa trên dữ liệu đã dùng khi fit. |
| Chuỗi kiểm thử C03–C06 với dữ liệu tổng hợp | Trên fixture XYZ của C03, RMS vị trí điểm ảnh giảm từ 59,80 px xuống 5,75 px, tương đương 90,4%. C04–C06 kiểm tra phép warp GPU, mã hóa và truyền LAN bằng dữ liệu tổng hợp. | Mức giảm RMS thuộc fixture tổng hợp. Chất lượng chống rung trên video thật hiện được đánh giá trực quan. |

## Giới hạn và kết luận

Lookahead 15 frame tương đương 500 ms ở 30 fps, trước phần xử lý và nhận hình. Mốc 578 ms được đo đến đầu vào encoder trên Pi. Độ trễ tới màn hình laptop chưa được đo.

Prototype đã trình diễn được đường xử lý ba trục từ camera và IMU thật qua GPU, bộ mã hóa phần cứng và mạng Ethernet. C02 vẫn chưa đạt đầy đủ ngưỡng nghiệm thu hiệu chuẩn camera–IMU. Kết quả định lượng từ fixture tổng hợp và đánh giá trực quan từ video thật là bằng chứng cho hai phạm vi thử nghiệm tương ứng.
