# VPS bridge for Local AI Gateway

This setup publishes the API from the Windows computer running Ollama through a VPS, without opening a port on the Windows computer.

```text
API client --HTTPS--> VPS / Caddy --HTTP--> VPS bridge
                                         --SSH reverse tunnel--> Windows gateway --> Ollama
```

The bridge only forwards `GET /v1/models` and `POST /v1/chat/completions`. The Windows gateway still checks the bearer API key.

## Requirements

- An Ubuntu/Debian VPS with a public, static IP and SSH access.
- A domain pointing to the VPS IP for the recommended HTTPS setup.
- Python 3 on the VPS.
- Windows OpenSSH Client on the computer running Ollama.
- This project and its Python environment on that Windows computer.

> **Do not expose the API over plain HTTP.** The bearer API key would be sent without encryption. Use HTTPS with a certificate valid for the hostname clients use. A domain pointing to the VPS is the simplest option.

## 1. Copy the bridge script to the VPS

Run this in PowerShell, replacing the placeholders:

```powershell
scp D:\local-ai\vps_bridge.py <VPS_USER>@<VPS_IP>:/tmp/vps_bridge.py
```

On the VPS:

```bash
sudo mkdir -p /opt/local-ai
sudo mv /tmp/vps_bridge.py /opt/local-ai/vps_bridge.py
```

The bridge defaults to `127.0.0.1:8766`. It is intentionally bound to loopback; Caddy will connect to it locally.

## 2. Run the bridge as a systemd service

Create `/etc/systemd/system/local-ai-bridge.service`. Replace `YOUR_VPS_USER` with the Linux account used to administer the VPS:

```ini
[Unit]
Description=Local AI VPS bridge
After=network.target

[Service]
Type=simple
User=YOUR_VPS_USER
WorkingDirectory=/opt/local-ai
ExecStart=/usr/bin/python3 /opt/local-ai/vps_bridge.py
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true

[Install]
WantedBy=multi-user.target
```

Then enable and start it:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now local-ai-bridge
sudo systemctl status local-ai-bridge
```

The service should report that it is listening on `127.0.0.1:8766`.

## 3. Configure HTTPS on the VPS

Create a DNS `A` record for your domain pointing to the VPS IP. If Caddy is not already installed, install it from its official Debian/Ubuntu repository:

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
    | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
    | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update
sudo apt install -y caddy
```

Add this site to `/etc/caddy/Caddyfile`, replacing the example hostname:

```caddy
your-domain.example {
    reverse_proxy 127.0.0.1:8766
}
```

Validate and reload Caddy:

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Allow inbound TCP ports `80` and `443` in both the VPS firewall and the VPS provider's firewall/security-group settings. Caddy uses these for HTTPS certificate provisioning and API traffic.

If your VPS provider only permits a custom public port, configure the HTTPS listener and certificate validation for that port/provider; do not replace HTTPS with plain HTTP.

Do **not** expose ports `8766` or `18765` to the Internet. The reverse SSH tunnel will bind port `18765` to VPS loopback only.

## 4. Start the gateway on Windows

In PowerShell, from `D:\local-ai`, set a long, random API key and start the gateway in local-only mode:

```powershell
$env:LOCAL_AI_API_KEY = "<your-long-random-secret>"
.\.venv\Scripts\python.exe .\local_ai_gateway.py --local-only
```

Use the **same key** in API clients. Keep this PowerShell window open. The key is available only in this window unless you configure it in the Windows user environment; if you restart the gateway, set the same key again so existing clients keep working.

`--local-only` avoids starting a Cloudflare Quick Tunnel. The gateway remains available locally at `127.0.0.1:8765`.

## 5. Start the SSH reverse tunnel

Open a second PowerShell window on Windows. Replace the VPS username and IP:

```powershell
while ($true) {
    ssh -NT `
        -o ExitOnForwardFailure=yes `
        -o ServerAliveInterval=30 `
        -o ServerAliveCountMax=3 `
        -R 127.0.0.1:18765:127.0.0.1:8765 `
        <VPS_USER>@<VPS_IP>
    Start-Sleep -Seconds 5
}
```

This reconnects after an SSH disconnect. SSH key-based login is recommended so reconnects do not wait for a password prompt. Keep this window open too; stop the reconnect loop with `Ctrl+C`.

The VPS SSH server must allow remote TCP forwarding (`AllowTcpForwarding remote` or `yes`). The default on many VPS installations already allows it. Do not enable `GatewayPorts`; the `-R` command above deliberately listens only on `127.0.0.1` at the VPS.

## 6. Test the API

Once the gateway and SSH tunnel are running, test from PowerShell. Set the same API key in that window:

```powershell
$env:LOCAL_AI_API_KEY = "<the-same-secret>"
curl.exe -i "https://your-domain.example/v1/models" `
    -H "Authorization: Bearer $env:LOCAL_AI_API_KEY"
```

A successful request returns HTTP `200` and a JSON model list. Configure OpenAI-compatible clients with:

```text
Base URL: https://your-domain.example/v1
API key:  the same LOCAL_AI_API_KEY
Model:    the model configured in local_ai_gateway.py (default: gemma4:latest)
```

## Troubleshooting

- **HTTP 502 / “Could not reach the local AI gateway”**: check that the Windows gateway and SSH tunnel are both running. On the VPS, `sudo journalctl -u local-ai-bridge -f` shows bridge logs.
- **HTTP 401**: the client API key does not match `LOCAL_AI_API_KEY` used when starting the Windows gateway.
- **SSH says forwarding failed**: check that port `18765` is not already occupied and that SSH remote forwarding is allowed by the VPS.
- **Domain does not connect or HTTPS certificate fails**: confirm its DNS points to the VPS and that inbound TCP `80` and `443` are allowed.
- **The service is unreachable after the computer sleeps or loses network**: wake the computer and let the SSH loop reconnect. The Windows computer and Ollama must stay on and connected for the API to work.

### Optional bridge settings

The defaults are appropriate for the instructions above. They can be overridden with environment variables on the VPS:

- `VPS_BRIDGE_HOST` (default `127.0.0.1`)
- `VPS_BRIDGE_PORT` (default `8766`)
- `VPS_BRIDGE_UPSTREAM` (default `http://127.0.0.1:18765`)

Keep the bridge on loopback when using Caddy on the same VPS.
