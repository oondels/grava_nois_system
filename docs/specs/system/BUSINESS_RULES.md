# Edge Business Rules

Contrato administrativo vigente: [DEVICE_RELIABILITY.md](./DEVICE_RELIABILITY.md). `.env` usa controle v2 integralmente assinado, sem fallback v1; comandos usam IPC durável v2 e ACK aplicativo assinado. Registros históricos de fase 1 não descrevem o dispatcher ativo.


## Contrato diferido v3 (opt-in)

Para trabalhos v3 de fixed, rejeição específica de horário preserva o lance em BLOCKED; falha terminal também conserva arquivos. Isso substitui o descarte legado somente nesse caminho. Cliente poderá configurar janelas adicionais pelo app/backend autorizado; madrugada obrigatória e credenciais não são alteráveis. O edge ainda exige adaptação do RBAC/schema no backend antes de produção.

Detalhes e dependências de liberação: [DEFERRED_PROCESSING.md](DEFERRED_PROCESSING.md).

## Captura rental

- `fixed` exige `GN_CLIENT_ID` e `GN_VENUE_ID`; `rental` exige ambos vazios.
- Rejeições `rental_not_found_for_capture`, `rental_upload_grace_expired` e de proprietário/device são definitivas e não geram retry.
- A mesma classificação definitiva se aplica quando a rejeição ocorre no finalize; o item não pode permanecer em `upload_failed`.
- O device nunca escolhe `rental_id` ou usuário: envia `captured_at` assinado e a API faz a resolução autoritativa.
- A associação local offline usa somente manifesto de agenda HMAC emitido pela API; sem correspondência, o clipe fica em quarentena por até `GN_RENTAL_QUARANTINE_TTL_HOURS`.
- Não existe retry automático da fila rental ao reconectar. Inventário/upload exigem comando MQTT assinado; `endsAt + uploadGraceHours` e cancelamento excluem os arquivos locais.

## Trigger and time-window rules

- trigger físico/local só gera highlight dentro da janela horária configurada;
- se estiver fora da janela, o build deve ser ignorado localmente;
- `GN_START_TIME`, `GN_END_TIME` e `GN_TIME_ZONE` controlam a janela;
- em modo `auto`, Raspberry usa GPIO e outros hosts usam Pico serial.

## Trigger source resolution

- `GN_TRIGGER_SOURCE` aceita `auto`, `gpio`, `pico`, `both`;
- `gpio` sem GPIO válido tenta fallback para Pico;
- Pico só é habilitado com porta válida;
- a detecção de Pico prioriza `/dev/serial/by-id`.

## Concurrency rules

- trigger global (ENTER, GPIO, token Pico global) faz fan-out para câmeras sem `pico_trigger_token` dedicado;
- se todas as câmeras tiverem token dedicado, o fan-out global continua disparando todas (modo de debug/fallback);
- token Pico dedicado dispara apenas a câmera correspondente, não as demais;
- cada câmera possui `capture_lock` próprio — um highlight novo não sobrepõe outro em construção da mesma câmera;
- cooldown de trigger físico (GPIO/Pico) é por câmera via `_cooldown_until`; câmeras em cooldown são ignoradas individualmente sem bloquear as demais.

## Regras do Pico V2 operacional

O contrato completo dos dois modelos esta em [`docs/PICO_MODELS.md`](../../../docs/PICO_MODELS.md). As regras abaixo se aplicam somente ao V2.

- `raspberry_pico/main.py` permanece como firmware V1 de fallback; o V2 opt-in fica em `raspberry_pico/main_operational_v2.py`;
- BTN1/BTN2 continuam dedicados a câmeras; o botão administrativo usa 2 cliques para diagnóstico, 3 para manutenção temporária e 5 para restart do container;
- holds de 2-3 s, 4-5 s, 8-10 s e >=12 s executam respectivamente self-test, trigger global, arm de poweroff e pull/recreate;
- poweroff exige um clique de confirmação em até 5 s e `GN_PICO_HOST_SHUTDOWN_ENABLED=1`;
- manutenção dura até 15 minutos, toggle explícito ou restart, e bloqueia ENTER, GPIO e triggers Pico sem interromper câmera, buffer ou worker;
- câmera `READY` exige todas as câmeras habilitadas com FFmpeg vivo e buffer recente; subconjunto pronto é `DEGRADED`;
- diagnóstico local valida serial, câmera e buffer; MQTT desconectado é informado pelo LED, mas não reprova o diagnóstico;
- heartbeat edge-Pico ocorre a cada 2 s; ausência por 10 s gera alerta visual, sem restart automático;
- o manifesto rental local já é confiável e assinado, mas o estado visual de locação permanece reservado até ser integrado ao monitor operacional do Pico;
- rejeições definitivas por locação inexistente, grace period ou janela permitida geram feedback visual quando o Pico V2 está conectado.

## Queue and retry rules

- `queue_raw` é a fila de entrada do worker;
- cada item possui vídeo + sidecar JSON;
- lock por `.lock` evita processamento duplicado;
- `GN_MAX_ATTEMPTS` limita retries;
- reprocessamento considera idade mínima e backoff;
- sidecar sem estado elegível não deve ser reprocessado arbitrariamente.

## File lifecycle rules

- highlights brutos nascem em `recorded_clips/`;
- após enqueue, o raw vai para `queue_raw/`;
- arquivos processados em modo normal geram artefato em `highlights_wm/`;
- em `DEV=true`, o sidecar pode permanecer em `queue_raw/` com status `dev_local_preserved`;
- falhas de build vão para `failed_clips/build_failed`;
- falhas de upload/retry podem ir para `failed_clips/upload_failed`.

## Upload and finalize rules

- o edge não envia binário via backend, usa signed URL;
- finalize deve enviar `size_bytes`, `sha256` e opcionalmente `etag`;
- HMAC é obrigatório nas rotas protegidas;
- `DEVICE_SECRET` nunca deve aparecer em log.

## API error policy rules

Erros que devem levar à exclusão do registro local:

- `missing_headers`
- `invalid_timestamp`
- `invalid_nonce`
- `invalid_body_hash`
- `invalid_signature_format`
- `device_not_found`
- `device_revoked`
- `client_mismatch`
- `missing_raw_body`
- `integrity_failed`
- `signature_mismatch`
- `device_not_authenticated`

Também devem excluir localmente mensagens com snippet:

- `forbidden - video does not belong to device client`

Também devem excluir localmente conflitos de negócio não-retriáveis:

- `HTTP 409` com mensagem de transição inválida para reupload

## Business-hours rejection rule

- se a API rejeitar o registro com `request_outside_allowed_time_window`, o worker não deve fazer retry;
- esse caso não deve alimentar `failed_clips`;
- o registro local deve ser descartado.

## Mode rules

### Light mode

- novos clipes copiam o highlight sem watermark, crop ou thumbnail local; políticas antigas mantêm seu encode congelado;
- se `capture.rtsp.profile` não estiver explícito, infere perfil RTSP `compatible`;
- novos clipes preservam enquadramento; `verticalFormat` permanece apenas em políticas antigas;
- preserva upload e finalize.

### DEV mode

- não chama API externa;
- não gera retry remoto;
- marca o item como `dev_local_preserved`;
- preserva artefatos locais para inspeção e bloqueia reprocessamento automático.

## Logging rules

- logs devem truncar assinatura HMAC;
- logs devem evitar segredos, tokens e credenciais;
- sidecars de retry não devem persistir URLs assinadas de upload em claro;
- erros operacionais devem preservar contexto suficiente para auditoria local.

## MQTT presence rules

- MQTT deve poder ser desligado integralmente por configuração;
- `GN_MQTT_BROKER_URL` aceita apenas `mqtt://` e `mqtts://`; `ws://`/`wss://` e aliases não TCP são rejeitados porque o cliente usa transporte Paho TCP/TLS;
- indisponibilidade do broker não pode interromper captura, trigger, worker ou retry local;
- falha de câmera, FFmpeg, backend, S3 ou internet não pode impedir publicação de status MQTT quando o broker estiver acessível;
- MQTT deve iniciar antes das câmeras para reportar `UNAVAILABLE`/`ERROR` em vez de deixar o device invisível;
- `presence` deve distinguir `online`, `offline` limpo e `offline` por queda abrupta via `last will`;
- `heartbeat` deve atualizar `last_seen` sem gerar ruído excessivo de log;
- `heartbeat` e `state` devem carregar `boot_id` e sequência para correlação remota entre reconexões;
- `heartbeat` deve sobreviver a exceções de snapshot e publicar fallback seguro quando necessário;
- `state` deve expor saúde por câmera (`camera_status`, `ffmpeg_alive`, `restart_attempts`, `buffer_status`, `buffer_fresh`, `segment_age_sec`, `last_segment_at`) e métricas de fila/storage;
- trigger para câmera sem FFmpeg vivo, sem `SegmentBuffer` ou com buffer sem segmentos recentes não deve gerar clipe; deve registrar warning e publicar `capture.trigger_rejected` em `grn/devices/{device_id}/capture/events`;
- buffer sem segmentos recentes muda o diagnóstico da câmera para `UNAVAILABLE`, bloqueia clipes fantasmas e, se persistente, faz o supervisor reiniciar apenas o FFmpeg daquela câmera, sem reiniciar o container;
- quando o supervisor tenta recuperar FFmpeg/câmera, o snapshot pode expor `camera_status=RECONNECTING` e deve publicar `camera.reconnecting`, `camera.reconnected` ou `camera.restart_failed` em `capture/events`;
- eventos de `capture/events` devem ser assinados com `DEVICE_SECRET`/`GN_DEVICE_SECRET`; se MQTT estiver indisponível, devem ficar em outbox local para reenvio;
- `capture/events` usa sempre QoS 1 e envio dedicado de até 1 evento/s, sem drenar fila em callback de conexão, heartbeat ou produtor; cada evento permanece em disco até PUBACK. O histórico legado também respeita o limite.
- a mesma falha de câmera (`camera.reconnecting` ou `camera.restart_failed`, mesma câmera/tipo/motivo) é emitida no máximo uma vez por 300 s no processo; mudança de motivo ou recuperação permite novo registro imediato na fila. Recuperações e rejeições de gatilhos distintos não são consolidadas; a saúde atual continua em `state`/heartbeat.
- eventos de `diagnostics/events` devem ser assinados com `DEVICE_SECRET`/`GN_DEVICE_SECRET` e publicados em boot, shutdown limpo, conexão e desconexão MQTT;
- desconexão MQTT deve registrar motivo/timestamp local e não pode reiniciar o pipeline de captura por si só;
- `mqtt.log` deve ser separado do `app.log`;
- credenciais MQTT e `DEVICE_SECRET` nunca podem aparecer em logs;
- `device_id` usado em tópicos MQTT deve rejeitar separadores de nível e wildcards (`/`, `+`, `#`);
- `commands/in` e `commands/out` executam somente a allowlist administrativa autenticada e opt-in; `commands/ack` confirma persistência do resultado na API.

## Remote config rules

- configuração remota usa `config/desired`, `config/request`, `config/reported` e `config/state`, nunca `commands/in`;
- `desired_config` deve ser um objeto completo de configuração operacional não sensível;
- o edge valida `device_id`, `client_id`, `venue_id`, `schema_version`, `config_version`, `desired_hash`, expiração e assinatura HMAC; rental exige `client_id=null`/`venue_id=null`, e fixed exige o tenant/venue configurados;
- a assinatura usa `DEVICE_SECRET`/`GN_DEVICE_SECRET`; sem esse segredo, o payload é rejeitado;
- o report `config.reported` também é assinado com `DEVICE_SECRET`/`GN_DEVICE_SECRET` antes de ser enviado à API;
- `config.request` válido deve gerar `config.state` assinado com snapshot sanitizado da configuração efetiva;
- o edge publica `config.state` no boot para permitir bootstrap do `reportedConfig` persistido no backend;
- `config.reported` e `config.state` devem expor `last_applied_version` para permitir que o backend rebaseie desired config quando o device rejeitar versão antiga;
- `pending_version` no snapshot só pode ser inteiro quando houver pendência real; sem pendência, deve ser `null`;
- o cálculo de `reported_hash` do snapshot deve normalizar `float` inteiros para manter compatibilidade de hash com o backend;
- secrets, credenciais MQTT, tokens, `DEVICE_SECRET` e RTSP com `user:pass@` são rejeitados;
- campos que exigem restart são gravados em `config.pending.json` e reportados como `pending_restart`;
- antes de reportar `applied` ou `pending_restart`, o edge deve persistir os equivalentes operacionais no `.env` indicado por `GN_HOST_ENV_PATH`; falha restaura o estado anterior e resulta em `rejected`;
- `restart_after_apply` integra o canonical HMAC e só pode gerar intenção host-side após persistência e report bem-sucedidos;
- mudanças em domínios hot-reload-safe podem ser promovidas atomicamente para `config.json`;
- `config_version` menor que aplicada/pendente é rejeitada; versão igual com hash igual responde sem reaplicar; hash diferente na mesma versão é conflito;
- rejeição nunca sobrescreve `config.json` nem apaga a configuração aplicada atual.
- `cameras` presente na configuração gerenciada é autoritativo inclusive como array vazio ou com todas as câmeras desabilitadas;
- câmera habilitada sem URL RTSP ou com referência `env:` não resolvível é ignorada neste boot com aviso sem credenciais; não aciona fallback legado nem impede MQTT e serviços administrativos. Após corrigir a configuração, reinicie/recrie a captura. `GN_CAMERAS_JSON` malformado ou que não seja lista também permite startup sem câmeras.
## Operações administrativas

O edge aceita apenas `restart_container`, `reboot_host`, `pull_and_recreate` e `change_wifi` com feature flag, HMAC válido, device correspondente e validade futura. O ledger persistente por request, gravado com permissão `0600`, impede reexecução por redelivery QoS 1; resultados aguardam ACK aplicativo e não são truncados por quantidade.

- comandos desabilitados, expirados, com assinatura inválida ou fora da allowlist nunca chegam ao executor;
- o container não aceita imagem, tag, shell ou path arbitrário e não recebe o socket Docker;
- a senha Wi-Fi é decifrada somente após validação do envelope e segue ao runner em arquivo transitório `0600`; a intent contém apenas SSID e referência segura;
- o resultado do runner é observado após restart/reboot e publicado com HMAC, sem campos sensíveis.

## Watermarks v2 (2026-10-06)

O editor por câmera, contrato normalizado, catálogo durável, compatibilidade e implantação estão em [WATERMARK_LAYOUT.md](WATERMARK_LAYOUT.md). As regras anteriores de geometria fixa e troca de PNG permanecem apenas para devices sem layout v2.
