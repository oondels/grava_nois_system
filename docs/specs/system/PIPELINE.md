Faixas dinâmicas: perfil remoto por arena, PNG gerado no backend, aplicação sem restart e snapshots preservados. [Contrato](VIDEO_BRANDING.md#faixas-geradas-no-backend--atualização-dinâmica).

# Edge Pipeline

## Contrato diferido v3 (opt-in)

Com `processing.deferredEnabled=true` em fixed, o clique protege e copia segmentos fechados, publica manifesto v3 e retorna sem pós-buffer bloqueante. Concatenação, watermark e thumbnail passam pelo consumidor global. A descrição de `build_highlight`/`ProcessingWorker` abaixo continua aplicável ao caminho legado. Rental permanece nesse contrato próprio.

Detalhes e dependências de liberação: [DEFERRED_PROCESSING.md](DEFERRED_PROCESSING.md).

## Registro no modo rental

O processamento local é idêntico. Na reserva do upload, o cliente envia metadata para `POST /api/videos/rental/metadata`; upload S3 e finalize continuam usando os contratos assinados existentes. O `captured_at` original determina a locação, e não o horário do retry.
Tanto o worker quanto `retry_upload.py` extraem o registro do envelope oficial `{ data: { clip } }` (com fallback legado). Erro definitivo de autorização/período/device no finalize é propagado para a política externa, que remove vídeo e sidecar locais.

Quando o envio rental falha, o worker move o artefato já processado e o sidecar para `rental_clips_generated/{rentalId}`. Sem agenda assinada válida, usa `quarantine/` por no máximo 48 horas. A reconexão apenas atualiza o manifesto; `rental/clips/request` com ação `upload` é o único gatilho de reenvio e reutiliza o artefato sem aplicar watermark novamente.

## 1. Capture bootstrap

O bootstrap de captura é resiliente e não deve bloquear MQTT/presença nem o handshake Pico/LED. Para cada `CaptureConfig`:

1. limpa buffer antigo;
2. cria diretórios necessários;
3. cria `CameraRuntime` com `camera_status=STARTING`, sem abrir RTSP/FFmpeg no thread principal;
4. inicia listeners de trigger, incluindo Pico serial e handshake `GRN_STARTED` -> `ACK_GRN_STARTED`;
5. inicia um supervisor por câmera em background;
6. o supervisor faz a primeira tentativa de FFmpeg, cria `SegmentBuffer` e marca `camera_status=OK`;
7. se FFmpeg falhar, marca `camera_status=UNAVAILABLE`, mantém o edge vivo e tenta novamente com backoff.
8. se FFmpeg continuar vivo mas o buffer ficar sem segmentos novos de forma persistente, o supervisor encerra apenas esse FFmpeg e entra no mesmo fluxo de restart/backoff.

Entradas possíveis:

- `GN_CAMERAS_JSON`
- `GN_RTSP_URLS`
- `GN_RTSP_URL`
- fallback para `v4l2` local

## 2. Continuous capture

FFmpeg gera segmentos contínuos de 1s ou `capture.segmentSeconds`
(`GN_SEG_TIME` no modo legado). O buffer circular usa
`capture.bufferSeconds`/`GN_MAX_BUFFER_SECONDS`; sem override, sua capacidade é
`max(40, (preSegments + postSegments + 2) × segmentSeconds)`, incluindo dois
segmentos de margem.

Perfis de captura RTSP (`capture.rtsp.profile`):

- `hq` (padrão quando `lightMode=false`): passthrough `-c:v copy`, preserva qualidade original da câmera. Adequado para câmeras com timestamps estáveis.
- `compatible` (padrão quando `lightMode=true`): reencode libx264 com `fps_mode=vfr` e `force_key_frames`. Tolerante a DTS/PTS ruins e perda de pacotes.
- Profile explícito (`hq`/`compatible`) sempre tem precedência sobre inferência por `lightMode`.
- `capture.rtsp.reencode` (null/true/false): override explícito do reencode, independente do profile.

O `SegmentBuffer`:

- indexa segmentos disponíveis;
- mantém janela deslizante;
- remove arquivos excedentes do buffer.

Quando a câmera está indisponível (`proc=None`, processo encerrado ou `segbuf=None`) ou quando o último segmento está velho demais, triggers para aquela câmera são ignorados com warning. Isso evita build com segmentos antigos e mantém os demais módulos operando. A queda real do processo FFmpeg continua sendo tratada pelo supervisor; buffer stale persistente reinicia apenas o FFmpeg da câmera afetada, sem reiniciar o container nem forçar restart do sistema.

## 3. Trigger flow

Origens suportadas:

- ENTER
- GPIO
- Pico serial (global ou por câmera)

O listener `main._listen_for_enter` registra a recepção antes de enfileirar o horário original e o instante monotônico; EOF avisa que ENTER está indisponível, sem desligar os demais gatilhos. A quebra de linha do terminal não significa rejeição. No fluxo diferido, admissão apenas inicia `PREPARING`; logs separam câmera/buffer indisponível, início e resultado `capture.preserved`/`capture.not_preserved`. O resultado da preservação não é confirmação de upload/ACK MQTT. Cobertura com pseudo-terminal em `tests.test_terminal_trigger`.

Resolução de origem:

- `auto`
- `gpio`
- `pico`
- `both`

Antes do build:

1. o trigger pode passar por janela horária local;
2. GPIO/Pico respeitam cooldown por câmera (`_cooldown_until`);
3. o runtime da câmera é validado: FFmpeg precisa estar vivo e `SegmentBuffer.diagnostics()` precisa retornar `buffer_fresh=true`;
4. se a câmera não estiver pronta, o edge publica `capture.trigger_rejected` em `grn/devices/{device_id}/capture/events` e não chama `build_highlight()`;
5. o evento é roteado conforme o tipo:
   - **ACK Pico** (`ACK_GRN_STARTED`): confirmação do handshake iniciado pelo edge; interrompe novos reenvios de `GRN_STARTED` e é ignorado no fluxo de câmera/Docker;
   - **Token Pico dedicado** (`pico_trigger_token` da câmera): dispara apenas a câmera correspondente;
   - **Token Pico global** (`GN_PICO_TRIGGER_TOKEN`) ou ENTER/GPIO: fan-out para câmeras sem token dedicado (fallback: todas, se todas tiverem token);
   - **Token desconhecido**: ignorado com `warning`, listener não interrompe.

## 4. Build highlight

Em `build_highlight()`:

1. espera o pós-buffer;
2. calcula segmentos necessários;
3. lê snapshot do buffer;
4. cria manifesto de concat;
5. concatena diretamente para `.mp4` temporário com `ffmpeg -f concat -c copy`;
6. promove o `.tmp.mp4` para o arquivo final;
7. salva em `recorded_clips/` com nome `highlight_{camera_id}_{timestamp}.mp4`.

Se falhar:

- move saídas parciais para `failed_clips/build_failed`;
- grava `.error.txt`.

## 5. Enqueue

`enqueue_clip()`:

1. calcula tamanho;
2. calcula SHA256 (omitido em light mode para reduzir CPU);
3. extrai metadados com `ffprobe`;
4. cria sidecar JSON;
5. move o vídeo para `queue_raw/`.

Campos típicos do sidecar:

- `type`
- `created_at`
- `file_name`
- `size_bytes`
- `sha256`
- `meta`
- `pre_seconds`
- `post_seconds`
- `pre_segments`
- `post_segments`
- `seg_time`
- `status`

No sidecar v2 da clean architecture, o checkpoint `REGISTERED` guarda apenas o ID remoto. A `upload_url` e seus headers assinados ficam somente em memória e são renovados por novo registro idempotente após restart. O checkpoint `UPLOADED` persiste tamanho, SHA-256 e ETag para que o finalize mantenha a validação de integridade sem repetir o upload.
Ao importar sidecar legado, `remote_finalize.status=ok` prevalece sobre o status intermediário e torna o job `FINALIZED`, evitando nova finalização.

## 6. Worker main path

`ProcessingWorker._scan_once()`:

1. lista `*.mp4` na fila;
2. garante sidecar JSON;
3. cria lock `.lock` por arquivo;
4. chama `_process_one()`.

## 7. Worker processing path

Novos clipes seguem [VIDEO_BRANDING](VIDEO_BRANDING.md): institucional no topo
esquerdo, arena no topo direito e arte de patrocinadores sobreposta na parte inferior.
Não há crop da câmera nem aumento de altura. Dimensões vêm do arquivo real; a faixa
cobre cerca de 13,89% da cena. Sem patrocinadores válidos, essa região fica livre.
Snapshots legados `watermark_snapshot` v2, `branding.version=1`, políticas anteriores
e vídeos finais prontos conservam a composição admitida.

### Normal mode (light_mode=false)

1. congela modo, qualidade e assets em `media_policy` antes do encode;
2. compõe com `hqCrf`/`hqPreset`, uma passagem H.264, áudio copiado;
3. promove o MP4 final e extrai thumbnail JPEG local desse arquivo;
4. registra metadados, tamanho e SHA-256 do arquivo final;
5. envia por URL assinada e chama finalize;
6. remove vídeo, sidecar e thumbnail somente após sucesso confirmado.

### Light mode (light_mode=true)

Novos clipes copiam o highlight concatenado sem watermark, crop ou thumbnail local.
Registro, hash, upload, finalize e recuperação continuam iguais. `lmCrf`/`lmPreset`
permanecem compatíveis com filas antigas; não causam novo encode no worker leve.
O perfil de captura RTSP continua inalterado.

### DEV mode

1. não chama backend;
2. marca `remote_registration` como `skipped`;
3. marca o sidecar como `dev_local_preserved`;
4. preserva artefatos locais úteis para inspeção;
5. interrompe antes da limpeza final de sucesso.

## 8. Retry and failed paths

Se `_process_one()` falhar:

- incrementa `attempts`;
- aplica política de falha;
- refileira ou move para `failed_clips`.

`_scan_retry_failed()`:

- revisita `failed_clips/upload_failed`;
- respeita `max_attempts`;
- respeita idade mínima e backoff;
- só reprocessa estados elegíveis.

Uma varredura horária remove após 30 dias somente vídeos/sidecars legados com `status=failed` ou retry de upload comprovadamente esgotado. Sidecar ausente/corrompido, `.lock`, marcador `.deferred.json` e estados ainda elegíveis são preservados. O retry manual remove vídeo e sidecar após persistir o recibo de finalização; se o upload já ocorreu mas a finalização está incerta, mantém o item para reconciliação sem repetir o upload.

## 9. API interaction points

Chamadas principais:

- `register_clip_metadados`
- `upload_file_to_signed_url`
- `finalize_clip_uploaded`

As rotas protegidas por HMAC são:

- `POST /api/videos/metadados/client/:clientId/venue/:venueId`
- `POST /api/videos/:clipId/uploaded`

## 10. Local invariants agents must preserve

- sidecar e vídeo devem permanecer coerentes;
- locks `.lock` devem ser removidos no `finally`;
- `attempts` deve refletir o estado real de retry;
- `build_highlight()` não deve correr em paralelo para a mesma câmera;
- `build_highlight()` só deve ser chamado para câmera com FFmpeg vivo e `SegmentBuffer` ativo;
- a fila continua sendo filesystem-based, não DB-based.

## Watermarks v2 (2026-10-06)

O editor por câmera, contrato normalizado, catálogo durável, compatibilidade e implantação estão em [WATERMARK_LAYOUT.md](WATERMARK_LAYOUT.md). As regras anteriores de geometria fixa e troca de PNG permanecem apenas para devices sem layout v2.

Vínculos por câmera, ingestão e compatibilidade: [CAMERA_VENUE_ASSIGNMENTS](CAMERA_VENUE_ASSIGNMENTS.md).
