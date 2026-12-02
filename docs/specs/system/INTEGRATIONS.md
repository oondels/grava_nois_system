# Edge Integrations

Contrato administrativo vigente: [DEVICE_RELIABILITY.md](./DEVICE_RELIABILITY.md). `.env` usa controle v2 integralmente assinado, sem fallback v1; comandos usam IPC durável v2 e ACK aplicativo assinado. Registros históricos de fase 1 não descrevem o dispatcher ativo.


## Contrato diferido v3 (opt-in)

A configuração usa os mesmos quatro canais MQTT existentes. Telemetria v2 acrescenta ACK aplicativo em `capture/events/ack` e `state/ack`: PUBACK não confirma persistência. O backend implementa essas extensões e discrimina snapshot operacional de presença no canal state; validar o conjunto em homologação. Ingestão oficial metadados → S3 → uploaded permanece. Não habilitar em produção antes da homologação integrada e no hardware mínimo.

Detalhes e dependências de liberação: [DEFERRED_PROCESSING.md](DEFERRED_PROCESSING.md).

## Integração rental

- Em `GN_DEVICE_MODE=rental`, metadata segue para `/api/videos/rental/metadata` e mensagens MQTT mantêm `client_id=null` e `venue_id=null`.
- `device_id`, timestamp, nonce e assinatura HMAC permanecem obrigatórios; `X-Client-Id` é omitido e o backend resolve cliente/locação pelo device e `captured_at`.
- A resposta de metadata segue `{ data: { clip: { clip_id, upload_url, ... } } }`; worker e retry usam um extrator comum e rejeitam respostas sem objeto de clipe.
- Na conexão MQTT, o edge publica `rental/schedule/request`; a API responde em `rental/schedule/desired` com intervalos, tolerâncias e locações canceladas.
- A API publica `rental/clips/request` com ação `inventory` ou `upload`; o edge responde em `rental/clips/reported` com contagem, bytes e resultado, sem expor paths locais.
- Os quatro tópicos usam JSON canônico, HMAC-SHA256/base64 por `DEVICE_SECRET`, `device_id`, `request_id` e expiração curta nos comandos da API. Mensagem inválida, expirada ou divergente é rejeitada sem executar upload/exclusão.

## Environment and settings

Config principal em [`src/config/config_loader.py`](../../../src/config/config_loader.py) e [`src/config/settings.py`](../../../src/config/settings.py), com bootstrap complementar em `main.py`.

Variáveis importantes:

### Capture

- `GN_CAMERAS_JSON`
- `GN_RTSP_URLS`
- `GN_RTSP_URL`
- `GN_SEG_TIME`
- `GN_RTSP_PRE_SEGMENTS`
- `GN_RTSP_POST_SEGMENTS`
- `GN_BUFFER_DIR`

### API

- `GN_API_BASE`
- `GN_API_TOKEN`
- `GN_CLIENT_ID`
- `GN_VENUE_ID`
- `DEVICE_ID`
- `DEVICE_SECRET`
- `GN_HMAC_DRY_RUN`

### Trigger

- `GN_TRIGGER_SOURCE`
- `GN_GPIO_PIN`
- `GN_GPIO_COOLDOWN_SEC`
- `GN_GPIO_DEBOUNCE_MS`
- `GN_PICO_PORT`
- `GN_PICO_TRIGGER_TOKEN`

### Runtime

- `GN_LIGHT_MODE`
- `GN_MAX_ATTEMPTS`
- `VERTICAL_FORMAT`
- `GN_HQ_CRF`
- `GN_HQ_PRESET`
- `GN_LM_CRF`
- `GN_LM_PRESET`
- `GN_WM_REL_WIDTH`
- `GN_WM_OPACITY`
- `GN_WM_MARGIN`
- `DEV`
- `GN_TRIGGER_MAX_WORKERS`
- `GN_AGENT_VERSION`
- `GN_RENTAL_CLIPS_DIR`
- `GN_RENTAL_QUARANTINE_TTL_HOURS`

### RTSP tuning

- `GN_RTSP_PROFILE`
- `GN_RTSP_REENCODE`
- `GN_RTSP_FPS`
- `GN_RTSP_GOP`
- `GN_RTSP_PRESET`
- `GN_RTSP_CRF`
- `GN_RTSP_USE_WALLCLOCK`
- `GN_RTSP_LOW_LATENCY_INPUT`
- `GN_RTSP_LOW_DELAY_CODEC_FLAGS`

### MQTT

- `GN_MQTT_ENABLED`
- `GN_MQTT_BROKER_URL`
- `GN_MQTT_HOST`
- `GN_MQTT_PORT`
- `GN_MQTT_USERNAME`
- `GN_MQTT_PASSWORD`
- `GN_MQTT_CLIENT_ID`
- `GN_MQTT_KEEPALIVE`
- `GN_MQTT_HEARTBEAT_INTERVAL_SEC`
- `GN_MQTT_TOPIC_PREFIX`
- `GN_MQTT_QOS`
- `GN_MQTT_RETAIN_PRESENCE`
- `GN_MQTT_TLS`

### Time window

- `GN_TIME_ZONE`
- `GN_START_TIME`
- `GN_END_TIME`

## FFmpeg / ffprobe

Dependências obrigatórias:

- `ffmpeg`
- `ffprobe`

Uso:

- segmentação contínua;
- concat/remux;
- watermark;
- crop vertical opcional;
- inspeção de metadados.

Observação:

- o worker normal usa `generate_thumbnail` sobre o MP4 final; modo leve novo não gera JPEG local. O diferido mantém seu gerador sobre o artefato final. Veja [VIDEO_BRANDING](VIDEO_BRANDING.md).

## Backend API

Cliente: [`src/services/api_client.py`](../../../src/services/api_client.py)

Chamadas principais:

- registro de metadados
- upload para signed URL
- finalize

Observações:

- o cliente ainda aceita `Authorization: Bearer`, mas as rotas protegidas dependem de HMAC;
- `GN_HMAC_DRY_RUN` permite validar canonical string e headers sem chamar backend.

## MQTT broker

Cliente: `src/services/mqtt/mqtt_client.py`

Publicações da fase 1:

- `grn/devices/{device_id}/presence` (retained)
- `grn/devices/{device_id}/heartbeat`
- `grn/devices/{device_id}/state`
- `grn/devices/{device_id}/capture/events`
- `grn/devices/{device_id}/diagnostics/events`
- `grn/devices/{device_id}/config/reported`
- `grn/devices/{device_id}/config/state`

Tópicos de eventos ainda reservados:

- `grn/devices/{device_id}/events`
- `grn/devices/{device_id}/alerts`

Inscrições MQTT:

- `grn/devices/{device_id}/commands/in` — recebe operações administrativas assinadas quando a feature está habilitada;
- `grn/devices/{device_id}/config/desired` — recebe configuração operacional remota assinada.
- `grn/devices/{device_id}/config/request` — recebe solicitação assinada de snapshot atual da configuração efetiva.

Observações:

- `last will` marca `offline` quando a conexão cai abruptamente;
- o edge continua operando sem broker;
- o cliente MQTT usa reconexão explícita com backoff do Paho (`reconnect_delay_set(min_delay=1, max_delay=120)`);
- TLS usa validacao obrigatoria da cadeia (`ssl.CERT_REQUIRED`); falhas de certificado do broker nao devem ser contornadas com modo inseguro, e o cliente continua tentando reconectar ate o servidor ser corrigido;
- mensagens recebidas são despachadas para uma thread dedicada de handlers, evitando I/O síncrono no loop Paho;
- inscrições e listeners compartilham um lock curto de registro, separado do lock de lifecycle. A reconexão percorre snapshots estáveis; inscrições adicionadas nesse intervalo usam a conexão ativa, sem invalidar o percurso. Chamadas ao Paho e callbacks ocorrem fora do lock; listeners registrados durante um callback participam do próximo ciclo. Regressão concorrente em `tests/test_mqtt_client.py`, sem broker;
- heartbeat e state são protegidos contra exceções no snapshot provider;
- operações administrativas permanecem desabilitadas por padrão; quando habilitadas, exigem HMAC, expiração, identidade correspondente e allowlist fixa.
- o `device_id` usado no namespace `grn/devices/{device_id}/...` deve ser um único nível de tópico; valores com `/`, `+`, `#` ou byte nulo são rejeitados na montagem do tópico e fazem apenas a presença MQTT ser ignorada.

Exemplos rápidos por tópico:

- `presence`
  - tópico: `grn/devices/edge-test-01/presence`
  - payload típico: `status=online|offline`, `last_seen`, `queue_size`, `health`
- `heartbeat`
  - tópico: `grn/devices/edge-test-01/heartbeat`
  - payload típico: mesmo envelope base de presença com `status=online`
- `state`
  - tópico: `grn/devices/edge-test-01/state`
  - payload típico: envelope expandido com `cameras[]`, `runtime`, `camera_status`, `restart_attempts`, diagnóstico de buffer (`buffer_status`, `buffer_fresh`, `segment_age_sec`, `last_segment_at`) e métricas de storage/fila (`failed_clips_count`, `upload_failed_count`, `disk_free_bytes`, `storage_status`)
- `capture/events`
  - tópico: `grn/devices/edge-test-01/capture/events`
  - payload típico: `type`, `event_id`, `camera_id`, `reason`, `camera_status`, `buffer_status`, `restart_attempts`, `occurred_at` e assinatura HMAC
  - tipos publicados: `capture.trigger_rejected`, `camera.reconnecting`, `camera.reconnected` e `camera.restart_failed`
  - regra: registra rejeição de trigger por câmera/buffer indisponível e ciclo operacional de reconexão do FFmpeg/câmera
- `diagnostics/events`
  - tópico: `grn/devices/edge-test-01/diagnostics/events`
  - payload típico: `type`, `event_id`, `device_id`, `client_id`, `venue_id`, `boot_id`, `sequence`, `reason_code`, `occurred_at` e assinatura HMAC
  - tipos publicados: `device.boot`, `device.shutdown_clean`, `mqtt.connected`, `mqtt.disconnected`, `network.probe_failed` e `api.probe_failed`
  - regra: registra ciclo de vida e conectividade do edge para auditoria remota; payload não pode incluir secrets, tokens, credenciais MQTT ou URL RTSP com credenciais
- `events`
  - tópico reservado para eventos operacionais futuros; fase 1 não publica nele
- `alerts`
  - tópico reservado para alertas futuros; fase 1 não publica nele
- `commands/in`
  - recebe `device.operation.request` para `restart_container`, `reboot_host`, `pull_and_recreate` ou `change_wifi`
  - usa QoS 1, `request_id` idempotente, validade curta e HMAC-SHA256/base64 com `DEVICE_SECRET`
- `commands/out`
  - publica reports assinados de aceite e conclusão: `accepted`, `succeeded`, `failed` ou `expired`
  - resultado é sanitizado e não contém senha, token, assinatura recebida, path local ou conteúdo da intent
- `config/desired`
  - recebe envelope `config.desired` com `desired_config` completo, hash, expiração e assinatura HMAC
- `config/reported`
  - publica envelope `config.reported` com `status=applied|pending_restart|rejected`, versão, hash reportado, motivo seguro de rejeição, `last_applied_version`/`pending_version` e assinatura HMAC
- `config/request`
  - recebe envelope `config.request` assinado para solicitar snapshot atual do edge
- `config/state`
  - publica envelope `config.state` com `reported_config`, `reported_hash`, `has_pending_restart`, `last_applied_version`, `pending_version` e assinatura HMAC

## Request signing

Implementação em [`src/security/request_signer.py`](../../../src/security/request_signer.py)

Headers assinados:

- `X-Device-Id`
- `X-Client-Id`
- `X-Timestamp`
- `X-Nonce`
- `X-Body-SHA256`
- `X-Signature`

Canonical string:

- `v1:{METHOD}:{PATH}:{timestamp}:{nonce}:{bodySha256}`

## Retry upload diagnostics

`src/services/retry_upload.py` preserva sidecars enquanto upload/finalização estiverem pendentes ou incertos. Após recibo oficial de finalização persistido, remove vídeo e sidecar; uma execução posterior também reconcilia recibos antigos confirmados sem repetir upload. Respostas de backend são sanitizadas antes de persistir campos sensíveis como `upload_url` e `signed_upload_url`.

## Hardware integrations

### GPIO

- usa `pigpio` quando disponível;
- requer `pigpiod` acessível;
- botão esperado entre pino BCM e GND com pull-up interno.

### Pico serial

- descoberta automática por `/dev/serial/by-id`, `/dev/ttyACM*`, `/dev/ttyUSB*`;
- V1 e V2 preservam `GRN_STARTED`/`ACK_GRN_STARTED`, tokens dedicados e acoes Docker legadas;
- no V1, o LED unico confirma apenas o handshake serial;
- no V2, `PICO_CAPS`, `PING/PONG`, `STATE:*` e `FEEDBACK:*` controlam dois LEDs e a saude operacional;
- token global configurável por `GN_PICO_TRIGGER_TOKEN` (fan-out para câmeras sem token dedicado);
- cada câmera em `GN_CAMERAS_JSON` pode declarar `pico_trigger_token` próprio — quando recebido, dispara apenas aquela câmera sem acionar as demais;
- tokens `GN_PICO_DOCKER_PULL_TOKEN` e `GN_PICO_DOCKER_RESTART_TOKEN` são consumidos antes dos tokens de câmera para criar uma solicitação de manutenção Docker no `runtime_config`;
- `ACK_GRN_STARTED` recebido do Pico é logado como info e ignorado (não dispara câmera nem Docker);
- token desconhecido é logado como `warning` e ignorado; o listener não é interrompido.

O contrato completo e separado por modelo esta em [`docs/PICO_MODELS.md`](../../../docs/PICO_MODELS.md).

O edge não usa Docker socket. A execução real é responsabilidade do host instalado pelo `grava_nois_config` via systemd path/service, lendo `GN_DOCKER_ACTION_REQUEST_PATH`. Antes de pull/restart, o runner regenera `config.json` a partir do `.env` e aborta a ação se o conversor falhar. `PULL_DOCKER` faz pull e recreate; `RESTART_DOCKER` faz somente recreate. O edge persiste os campos operacionais recebidos remotamente no `.env` antes de solicitar essa ação, evitando reversão da configuração.

## WiFi Provisioning (hotspot local)

Scripts em `grava_nois_config/provisioning/`, instalados em `/opt/.grn/provisioning/` (root:root 700) durante preparação do device.
Dependências de sistema instaladas via `grava_nois_config/provisioning/install_provisioning.sh`:

| Pacote | Uso |
|--------|-----|
| `hostapd` | Criação do ponto de acesso WiFi (AP mode) |
| `dnsmasq` | DHCP para clientes do hotspot + DNS captive portal |
| `python3-flask` | Servidor web local de provisionamento (porta 80) |
| `wireless-tools` | `iwlist` para scan de redes WiFi disponíveis |
| `netplan.io` | Já presente no Ubuntu Server; usado para persistir credenciais |

Interfaces de integração:

- **`hostapd`**: configuração gerada dinamicamente em `/tmp/hostapd.conf`; SSID derivado do MAC da interface WiFi detectada (`iw dev`).
- **`dnsmasq`**: configuração gerada em `/tmp/dnsmasq-hotspot.conf`; DHCP `192.168.4.10–50`, DNS aponta tudo para `192.168.4.1`.
- **Flask** (`provisioning/provisioning_server.py`): endpoints `GET /`, `GET /scan`, `POST /configure`, `GET /status`; roda somente durante o modo hotspot.
- **Netplan** (`provisioning/netplan_writer.py`): lê, faz backup e reescreve `/etc/netplan/50-cloud-init.yaml`; executa `sudo netplan apply`; nunca loga a senha em texto claro.
- **sudoers** (`/etc/sudoers.d/gravanois-provisioning`): permite execução sem senha de `netplan apply`, `hostapd`, `dnsmasq` e `ip` pelo usuário do sistema.
- **systemd** (`systemd/grava-provisioning.service`): orquestra `wifi_check.sh → hotspot_up.sh → provisioning_server.py`; configurado para rodar **antes** do `docker.service`.

PIDs de `hostapd` e `dnsmasq` são salvos em `/tmp/hotspot.pid` para derrubada controlada via `hotspot_down.sh`.

## Local filesystem

Integrações locais relevantes:

- `/dev/shm/grn_buffer` ou diretório configurado
- `recorded_clips/`
- `queue_raw/`
- `highlights_wm/`
- `failed_clips/`
- `logs/`

O filesystem é parte do contrato operacional do sistema.

## Multi-camera support

`GN_CAMERAS_JSON` e `GN_RTSP_URLS` permitem múltiplas câmeras.

Consequências:

- diretórios podem ser isolados por `camera_id`;
- há um worker por câmera;
- trigger global faz fan-out para câmeras sem `pico_trigger_token` dedicado;
- `pico_trigger_token` por câmera em `GN_CAMERAS_JSON` habilita roteamento direto de botão → câmera.

Exemplo com token dedicado por câmera:

```json
[
  {
    "id": "cam_quadra1",
    "name": "Quadra 1",
    "rtsp_url": "rtsp://user:pass@192.168.1.101:554/stream",
    "enabled": true,
    "pico_trigger_token": "BTN_1"
  },
  {
    "id": "cam_quadra2",
    "name": "Quadra 2",
    "rtsp_url": "rtsp://user:pass@192.168.1.102:554/stream",
    "enabled": true,
    "pico_trigger_token": "BTN_2"
  }
]
```

Câmeras sem `pico_trigger_token` participam do fan-out global (`GN_PICO_TRIGGER_TOKEN`, ENTER, GPIO).
