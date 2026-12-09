# Dùng Ollama từ máy cá nhân qua WireGuard và VPS

Hướng dẫn này kết nối máy cá nhân tới Ollama chạy trên một máy Windows khác. VPS Ubuntu/Debian có IP tĩnh làm WireGuard hub, chuyển tiếp lưu lượng VPN giữa hai máy. Chỉ lưu lượng tới địa chỉ VPN của máy Ollama đi qua VPS; Internet thông thường trên máy cá nhân vẫn đi theo kết nối mạng hiện tại.

```text
Máy cá nhân (10.77.0.3)
       │ WireGuard
       ▼
VPS (10.77.0.1, IP công khai)
       │ WireGuard, chỉ định tuyến mạng 10.77.0.0/24
       ▼
Máy Ollama (10.77.0.2:11434)
```

Trong cấu hình này, máy cá nhân và máy Ollama đều chủ động kết nối ra VPS. Không cần mở cổng Ollama trên router nhà, không cần tên miền, Caddy, SSH reverse tunnel hay VPS bridge.

## Thông tin và địa chỉ dùng trong ví dụ

Thay các giá trị mẫu sau bằng thông tin của bạn:

| Thành phần | Giá trị mẫu |
|---|---|
| IP công khai của VPS | `<VPS_PUBLIC_IP>` |
| Cổng WireGuard trên VPS | UDP `51820` |
| IP VPN của VPS | `10.77.0.1` |
| IP VPN của máy Ollama | `10.77.0.2` |
| IP VPN của máy cá nhân | `10.77.0.3` |
| Mạng VPN | `10.77.0.0/24` |

Kiểm tra trước rằng `10.77.0.0/24` không trùng với mạng LAN/VPN khác mà bạn đang sử dụng. Nếu bị trùng, chọn một mạng riêng khác và thay nhất quán trong toàn bộ hướng dẫn.

## 1. Cài WireGuard

### VPS Ubuntu/Debian

SSH vào VPS và cài WireGuard:

```bash
sudo apt update
sudo apt install -y wireguard
```

Mở **UDP 51820** trong firewall của nhà cung cấp VPS. Nếu VPS đang dùng UFW, cũng cho phép cổng này:

```bash
sudo ufw allow 51820/udp
```

Không đóng cổng SSH hiện tại khi chỉnh firewall.

### Máy Ollama và máy cá nhân

Cài ứng dụng **WireGuard for Windows** trên cả hai máy Windows. Nếu máy cá nhân dùng hệ điều hành khác, cài ứng dụng WireGuard chính thức tương ứng.

Trên mỗi máy Windows, mở WireGuard và chọn **Add Tunnel → Add empty tunnel**. Ứng dụng sẽ tạo key pair. Ghi lại **Public key** của từng máy để đưa vào cấu hình VPS; giữ **Private key** trên chính máy đó, không gửi cho người khác.

## 2. Bật chuyển tiếp IPv4 trên VPS

WireGuard trên VPS cần chuyển tiếp gói tin giữa hai peer VPN:

```bash
echo 'net.ipv4.ip_forward=1' | sudo tee /etc/sysctl.d/99-wireguard-forward.conf
sudo sysctl --system
```

## 3. Tạo key cho VPS

Trên VPS:

```bash
sudo install -d -m 700 /etc/wireguard
sudo bash -c 'umask 077; wg genkey | tee /etc/wireguard/server.key | wg pubkey > /etc/wireguard/server.pub'
sudo cat /etc/wireguard/server.pub
```

Lưu **Public key** để đưa vào cấu hình của hai máy Windows. Không chia sẻ nội dung `server.key`.

## 4. Cấu hình WireGuard trên VPS

Tạo `/etc/wireguard/wg0.conf`:

```bash
sudo nano /etc/wireguard/wg0.conf
```

Dán cấu hình sau, thay các placeholder bằng key thật. Không giữ dấu `<` và `>`:

```ini
[Interface]
Address = 10.77.0.1/24
ListenPort = 51820
PrivateKey = <CONTENTS_OF_SERVER_PRIVATE_KEY>

[Peer]
# Máy Ollama
PublicKey = <OLLAMA_WINDOWS_PUBLIC_KEY>
AllowedIPs = 10.77.0.2/32

[Peer]
# Máy cá nhân
PublicKey = <PERSONAL_PC_PUBLIC_KEY>
AllowedIPs = 10.77.0.3/32
```

Để chèn private key, hiển thị nó trên VPS bằng `sudo cat /etc/wireguard/server.key` rồi dán vào dòng `PrivateKey`. Chỉ lưu private key trong file cấu hình trên VPS; không gửi key này cho các máy Windows.

Giới hạn quyền truy cập file và khởi động WireGuard:

```bash
sudo chmod 600 /etc/wireguard/wg0.conf
sudo systemctl enable --now wg-quick@wg0
sudo systemctl status wg-quick@wg0
```

### Cho phép peer-to-peer forwarding qua VPS

Nếu UFW đang hoạt động, cho phép định tuyến giữa các peer trên `wg0`:

```bash
sudo ufw route allow in on wg0 out on wg0 from 10.77.0.0/24 to 10.77.0.0/24
```

Nếu **không** dùng UFW, thêm hai dòng sau vào `[Interface]` trong `/etc/wireguard/wg0.conf`, rồi khởi động lại WireGuard:

```ini
PostUp = iptables -A FORWARD -i %i -o %i -s 10.77.0.0/24 -d 10.77.0.0/24 -j ACCEPT
PostDown = iptables -D FORWARD -i %i -o %i -s 10.77.0.0/24 -d 10.77.0.0/24 -j ACCEPT
```

```bash
sudo systemctl restart wg-quick@wg0
```

Các rule trên chỉ cho phép chuyển tiếp giữa các địa chỉ VPN qua `wg0`; không cấu hình VPS làm gateway Internet cho máy cá nhân.

## 5. Tạo tunnel trên hai máy Windows

Trên mỗi máy, vào WireGuard → **Add Tunnel → Add empty tunnel**. Dùng key pair mà ứng dụng vừa tạo và nhập cấu hình peer VPS.

### Máy chạy Ollama

```ini
[Interface]
PrivateKey = <OLLAMA_WINDOWS_PRIVATE_KEY>
Address = 10.77.0.2/32

[Peer]
PublicKey = <VPS_PUBLIC_KEY>
Endpoint = <VPS_PUBLIC_IP>:51820
AllowedIPs = 10.77.0.3/32
PersistentKeepalive = 25
```

### Máy cá nhân

```ini
[Interface]
PrivateKey = <PERSONAL_PC_PRIVATE_KEY>
Address = 10.77.0.3/32

[Peer]
PublicKey = <VPS_PUBLIC_KEY>
Endpoint = <VPS_PUBLIC_IP>:51820
AllowedIPs = 10.77.0.2/32
PersistentKeepalive = 25
```

Thay `<VPS_PUBLIC_KEY>` bằng public key của VPS ở bước 3. `AllowedIPs` ở mỗi máy Windows chỉ định tuyến địa chỉ VPN của máy còn lại qua tunnel; **không** đổi thành `0.0.0.0/0` hoặc `::/0`. Bấm **Save** rồi **Activate** tunnel trên cả hai máy.

`PersistentKeepalive = 25` giúp duy trì kết nối khi máy Windows ở sau router/NAT. Nếu VPS không báo handshake, kiểm tra IP công khai, UDP 51820 và firewall của nhà cung cấp VPS.

## 6. Cho phép máy cá nhân truy cập Ollama

Ollama thường chỉ lắng nghe `localhost`. Trên máy Ollama, cấu hình biến môi trường Windows `OLLAMA_HOST` thành:

```text
10.77.0.2:11434
```

Có thể đặt bằng PowerShell:

```powershell
[Environment]::SetEnvironmentVariable("OLLAMA_HOST", "10.77.0.2:11434", "User")
```

Thoát hoàn toàn Ollama từ khay hệ thống (system tray), sau đó mở lại để ứng dụng nhận biến môi trường mới. Nếu Ollama chạy dưới một tài khoản Windows/service khác, hãy đặt biến môi trường cho đúng tài khoản đó.

Mở **PowerShell as Administrator** trên máy Ollama và chỉ cho phép máy cá nhân truy cập cổng Ollama:

```powershell
New-NetFirewallRule `
    -DisplayName "Ollama over WireGuard" `
    -Direction Inbound `
    -Action Allow `
    -Protocol TCP `
    -LocalAddress 10.77.0.2 `
    -LocalPort 11434 `
    -RemoteAddress 10.77.0.3 `
    -Profile Any
```

Không tạo port-forward trên router cho cổng `11434`; không mở cổng này ra IP công khai.

## 7. Kiểm tra kết nối

Trên VPS, xem trạng thái tunnel:

```bash
sudo wg show
```

Sau khi hai tunnel được bật và có lưu lượng, mỗi peer cần hiển thị `latest handshake` gần đây.

Trên máy cá nhân chạy **Ubuntu**, kiểm tra API bằng `curl`:

```bash
curl -v --connect-timeout 5 http://10.77.0.2:11434/api/tags
```

Nếu đã cài `nc`, có thể chỉ kiểm tra cổng TCP:

```bash
nc -vz 10.77.0.2 11434
```
Trên máy cá nhân, mở PowerShell:

```powershell
Test-NetConnection 10.77.0.2 -Port 11434
curl.exe http://10.77.0.2:11434/api/tags
```

Lệnh đầu cần báo `TcpTestSucceeded : True`; lệnh thứ hai trả về JSON với danh sách model Ollama. Kiểm tra model đã tải trên máy Ollama bằng:

```powershell
ollama list
```

Trong ứng dụng hỗ trợ OpenAI-compatible API, nhập:

```text
Base URL: http://10.77.0.2:11434/v1
Model:    tên model từ ollama list, ví dụ gemma4:latest
API key:  để trống nếu ứng dụng cho phép
```

## Bảo mật và giới hạn

- Ollama thường không tự xác thực API bằng API key. Firewall ở máy Ollama trong hướng dẫn này giới hạn kết nối tới peer máy cá nhân.
- VPS là WireGuard hub. WireGuard mã hóa từng chặng, nhưng VPS kết thúc tunnel từ máy cá nhân rồi chuyển tiếp sang tunnel tới máy Ollama. Với API HTTP thường, VPS có thể đọc nội dung request khi chuyển tiếp. Chỉ dùng VPS mà bạn tin cậy; nếu cần bảo vệ nội dung khỏi VPS, cần thêm TLS đầu-cuối giữa ứng dụng và máy Ollama.
- Máy Ollama phải đang bật, có kết nối Internet và tunnel WireGuard đang hoạt động.
- Cấu hình này không cài Ollama lên VPS và không gửi toàn bộ lưu lượng Internet qua VPS.

## Khắc phục sự cố

- **Không có `latest handshake`:** kiểm tra `Endpoint`, public key, UDP 51820 ở cả firewall VPS và firewall nhà cung cấp; xác nhận tunnel đã Activate.
- **Có handshake nhưng không truy cập được cổng 11434:** kiểm tra Ollama đã khởi động lại sau khi đặt `OLLAMA_HOST`; kiểm tra firewall Windows có rule đúng địa chỉ `10.77.0.2` và `10.77.0.3`.
- **Kết nối VPN lên nhưng máy Windows không đến được máy Ollama:** kiểm tra IPv4 forwarding trên VPS và rule chuyển tiếp UFW/iptables ở bước 4.
- **Ứng dụng không nhận model:** xác nhận tên model chính xác bằng `ollama list`; thử API `/api/tags` trước để tách lỗi VPN khỏi cấu hình ứng dụng.
