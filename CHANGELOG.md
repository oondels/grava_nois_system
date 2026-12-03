## 2026-12-03 — Recuperação do catálogo de logos

- Reimporta PNGs locais íntegros quando o runtime recebe 404 watermark_asset_not_found; publica referências do próprio device sem alterar layout/configuração, arquivos ou snapshots.
- Mantém uma tentativa de recuperação por sincronização, erros de HTTP sanitizados e validação de hash/dimensões dos retornos. Exige frontend compatível e salvamento explícito para confirmar novas referências.
- Testes locais com arquivos/HTTP simulados; sem operação em dispositivos ou API real.

## 2026-12-02 — Escolha de cor do fundo das logos

- Renderiza preto/branco conforme backgroundColor de cada placement, com preto como padrão ausente. Anuncia capacidade adicional, preserva snapshots e usa a mesma passagem FFmpeg.
- Contratos e testes atualizados; sem migration, implantação ou homologação física.

## 2026-12-02 — Fundo independente das logos

- Desenha fundo preto na caixa de cada logo em uma passagem FFmpeg, com alpha independente. Preserva snapshots, áudio e modos; anuncia logoBackgroundVersion:1 e mantém valores ausentes transparentes.
- Testes locais isolados; sem implantação ou homologação física.

## 2026-12-02 — Sincronização de faixas por arena

- Recebe faixa consolidada por câmera e logo da arena do catálogo, sem montagem local de patrocinadores.
- Inventário periódico, capacidade, hash, revisão congelada e hot-reload; conversor preserva campo gerenciado.
- Mantém modos, metadados, thumbnail e compatibilidade com snapshots anteriores.

# Changelog

## 2026-12-02 — Rodapé dentro do quadro conforme referência

- Substitui a borda externa por faixa sobreposta, sem aumentar as dimensões dos vídeos novos. Padrão de 80/576 da altura: em 1024 × 576, ocupa as últimas 80 linhas.
- Fundo de ponta a ponta, opaco por padrão (`footerOpacity=1`), sem padding padrão. A faixa cobre a cena inferior; logos superiores e modos normal/leve/DEV permanecem.
- Novos snapshots branding v2; snapshots v1 e arquivos finais já gerados conservam sua composição para retries. Atualiza prévia e testes de pixels, dimensões e compatibilidade.


## 2026-12-02 — Identidade visual por arena no replay

- Novos clipes normais: Grava Nóis no topo esquerdo, arena no topo direito e arte consolidada de patrocinadores em borda adicionada abaixo do quadro, sem crop/redimensionamento da câmera.
- Configuração local `GN_VIDEO_BRANDING_JSON` por cliente/quadra, PNGs limitados/verificados, catálogo imutável e snapshots por clipe. Assets opcionais inválidos são omitidos; institucional obrigatório segue erro/retry.
- Modo leve novo copia o highlight sem watermark nem thumbnail local. Normal gera JPEG do MP4 final também no worker imediato; políticas anteriores mantêm compatibilidade.
- Retries reutilizam o artefato final, verificam hash e preservam a pendência em nova falha. Metadados/tamanho/hash descrevem os bytes enviados; HMAC, PUT e finalize permanecem no fluxo existente.
- Prévia sintética reproduzível e testes de geometria, isolamento, assets, mídia e recuperação. Sem deploy ou homologação física; AWS/API não alterados; ajuste de contain no frontend é entregue separadamente.


## Documentação operacional — 2026-11-05

- `docs(device)`: destaca vínculo obrigatório inclusive na quadra principal e orienta diagnóstico do 403 sem alterar snapshots ou política de filas.


## Unreleased

- `fix(config)`: conversor rejeita quadra inválida, aliases divergentes e vínculo rental antes da escrita; valida buffer local e impede perda de override manual no JSON sem ampliar o contrato MQTT. Instruções RTSP não expõem credenciais.
- `fix(video)`: alinha margem legada padrão em 5 px entre conversor, loader e processamento; preserva valores explícitos, inclusive margem zero, layouts v2 e snapshots armazenados.
- `test(config)`: contrato cruzado com host valida aplicação assinada e duas recriações consecutivas, preservando quadras, hash e buffer; cobre defaults, rejeições sem escrita e configurações fixed/rental com watermark v2.

- `fix(config)`: permite cameras[].venueId na configuração remota fixed com UUID validado; mantém campos desconhecidos/sensíveis e vínculos rental rejeitados.
- `fix(config)`: preserva a quadra por câmera no snapshot reportado, no arquivo operacional gerenciado, no conversor env_to_config e na leitura legada de GN_CAMERAS_JSON. Vínculo inválido nesse JSON não pode cair silenciosamente na câmera principal.
- `test(config)`: reproduz a rejeição original e a perda do vínculo ao regenerar; cobre recepção assinada, pending_restart, aplicação no startup, snapshot, UUID inválido, campos proibidos, rental e preservação no fallback. Sem operação física ou alteração de API, schema_version, filas e retenção.

- `fix(video)`: envia camera_id em novos clipes independentemente de venueId explícito, preserva origem nos reenvios e mantém compatibilidade das filas antigas. API rental aceita e persiste câmera/dispositivo e rejeita conflito de origem. Sem nova migration; publicar API antes do edge.

- `fix(video)`: omite com aviso logos do cliente ausentes no encode, em vez de bloquear o processamento e consumir retries; preserva a marca institucional obrigatória e as demais logos. Testes cobrem os filtros horizontal/vertical e layout v2, além de geração real com FFmpeg sem imagens do cliente.

- `fix(device)`: corrige polaridade dos LEDs do Pico V2 para circuitos ativos em nivel alto; permite configurar cada LED como ativo em nivel baixo pelas constantes do firmware. Testes cobrem camera pronta, conexao MQTT e compatibilidade eletrica legada; validacao fisica permanece pendente.
- `docs(config)`: documenta incompatibilidade entre pedidos administrativos antigos de `.env` e o controle HMAC v2, com orientacao para atualizar o build da API implantada.

- `fix(mqtt)`: evita rajadas de `capture/events` após reconexão: envio dedicado de até 1 evento/s, um PUBACK pendente, fila antiga em ordem cronológica e retenção até confirmação do broker. Falhas idênticas por câmera/tipo são limitadas a uma ocorrência por 5 minutos, com contador local; recuperações e novos gatilhos são preservados.

- `fix(config)`: câmera gerenciada sem `rtspUrl` ou com referência de ambiente ausente/vazia, como `GN_RTSP_URL` ou `GN_CAM01_RTSP_URL`, passa a ser ignorada neste boot com aviso sem credenciais, em vez de abortar a inicialização. Câmeras válidas continuam funcionando e clipes pendentes são preservados.
- `fix(config)`: `GN_CAMERAS_JSON` malformado ou que não seja uma lista permite iniciar sem câmeras; entradas sem `rtsp_url` são ignoradas. A lista `cameras` gerenciada continua autoritativa; sem lista gerenciada e sem fontes RTSP, permanece o fallback V4L2 em background.
- `fix(device)`: ausência de configuração RTSP não impede o início do MQTT e dos serviços administrativos, inclusive com zero câmeras ativas. Presença online continua exigindo identidade, configuração MQTT e conectividade válidas.
- `docs(config)`: documenta que câmeras ignoradas não aparecem no snapshot de câmeras em execução e exigem reinício/recriação da captura após corrigir o `.env`/configuração; o conversor `env_to_config.sh` permanece inalterado.
- `test(config)`: adiciona regressões de bootstrap sem hardware/rede para URLs ausentes, câmeras parcialmente configuradas, JSON inválido, preservação de clipes pendentes e inicialização dos serviços MQTT/admin. Validação do patch: 27 testes direcionados aprovados; suíte completa com 477 aprovados, um ignorado e seis falhas preexistentes reproduzidas no HEAD anterior.

- `docs(device)`: registra recuperação com captura parada como **implementada e validada no dispositivo piloto** em 2026-10-07, conforme confirmação do responsável pelos testes.
- `docs(config)`: registra configuração com reinício como **implementada e validada no dispositivo piloto** em 2026-10-07; a falha observada foi resolvida atualizando os scripts em `/opt/.grn/bin`.
- `docs(device)`: registra atualização remota de logos/imagens de watermark e ajuste de disposição (posicionamento e dimensionamento pelo layout da câmera) como **implementados e validados no dispositivo piloto** em 2026-10-07.
- `docs(device)`: registra coleta remota de diagnósticos e logs como **implementada e validada no dispositivo piloto** em 2026-10-07.

- `fix(device)`: corrige reinício de configuração pendente, recriação previsível com imagem local e feedback sanitizado de falhas do host.


- `feat(device)`: editor/contrato de watermarks v2 por câmera, catálogo de imagens e aplicação proporcional com confirmação remota; documentação e testes de compatibilidade.


- `feat(device)`: manutenção administrativa por agente independente no host, diagnóstico/logs sob demanda, transporte autenticado e logos do cliente sem reinício.
### Fixed

- `fix(config)`: limita conjuntamente os backups privados de `.env` a cinco cópias e 30 dias, sem criar nova cópia quando o conteúdo não muda; arquivos desconhecidos e symlinks não entram no expurgo.
- `fix(video)`: o retry manual remove vídeo e sidecar apenas após persistir uma finalização confirmada pela API. Recibos antigos confirmados são reconciliados sem novo upload; casos incertos ou sem sidecar permanecem para inspeção.
- `fix(storage)`: expira após 30 dias somente falhas terminais da fila legada e manifestos v3 `FINALIZED` já limpos. Trabalhos diferidos `FAILED`, `BLOCKED` e `DEV_PRESERVED` continuam preservados.
- `fix(mqtt)`: limita o outbox de eventos de captura a 64 MiB, reserva 8 MiB para erros e persiste o contador de eventos suprimidos na saturação.

### Documentation

- `docs(system)`: esclarece aplicação de `.env`/configuração admin, reinício por runner/Pico ou notebook e confirmação por novo `boot_id`.

## 2026-09-29

### Fixed
- `fix(security)`: controle admin .env v2 assinado integralmente, expiracao, correlacao, ledger privado e recuperacao sem reexecucao. Fixtures Python/TypeScript versionadas.
- `fix(device)`: admissao host com resultado explicito, IPC v2 por request, outbox de reports e ACK aplicativo; falhas nao viram falso aceite.
- `fix(runtime)`: probe de saúde verifica heartbeat do loop/PID e readiness das câmeras; Compose local usa diretório dedicado para `.env`.
- `fix(runtime)`: ENTER interrompivel e shutdown aguardado; adapter de comandos ainda nao migrado permanece inerte.
- `docs(system)`: API/frontend diferidos ja implementados; homologacao integrada e hardware minimo continuam gates de liberacao.

### Compatibility
- Atualizar API, runner e edge juntos com operacoes desabilitadas; sync .env v2 obrigatorio. Sem fallback de escrita v1 e sem downgrade destrutivo de filas v3.


## 2026-09-22

### Added
- `feat(edge)`: processamento diferido opt-in em fixed, staging/manifesto v3 persistente, segmentos fechados protegidos, política madrugada/janelas/inatividade e exclusão global de mídia.
- `feat(edge)`: checkpoints independentes de mídia/upload/finalize, importação não destrutiva v1/v2, alerta decimal abaixo de 4 GB e outbox operacional MQTT com ACK aplicativo.
- `test(edge)`: contratos simulados de agenda, persistência, migração, envio e telemetria; mídia sintética com FFmpeg real.

### Fixed
- `fix(config)`: rejeita versões antigas e conflito de hash, responde duplicatas sem reaplicar e recupera transação interrompida de configuração.
- `fix(edge)`: v3 preserva rejeição específica de horário; não converte falha de autenticação em retry nem apaga pendências.

### Deployment
- Desabilitado por padrão; exige backend/frontend adaptados, validação integrada e em hardware. Rental mantém comportamento atual. Ver `docs/specs/system/DEFERRED_PROCESSING.md`.

## 2026-08-20

### Added
- feat(device): comandos admin HMAC opt-in com expiracao, ledger idempotente, intents host-only e reports de conclusao.

## 2026-08-13

### Added
- `feat(config)`: configuração operacional MQTT passa a persistir atomicamente também no `.env` gerenciado, preservando segredos e permitindo restart remoto assinado após confirmação.
- `feat(rental)`: fila persistente `rental_clips_generated`, manifesto de agenda assinado e inventário/upload manual via MQTT para clipes gerados offline.
- `feat(rental)`: probe CLI sem efeitos colaterais expõe versão do agente e confirma suporte ao contrato rental tenantless.
- `feat(pico)`: firmware operacional V2 opt-in adiciona LEDs de estado, gestos administrativos, diagnóstico local, manutenção temporária e watchdog visual.
- `feat(pico)`: controlador serial único publica câmera/MQTT/upload, mantém heartbeat e preserva os tokens V1 de restart/pull e botões dedicados.
- `feat(device)`: poweroff confirmado via Pico usa intent host-only e permanece desabilitado por padrão.
- `docs(pico)`: guia canônico separa firmware V1 legado e V2 operacional, incluindo pinagem, gestos, LEDs e protocolo.

### Fixed
- `fix(config)`: backup do `.env` operacional recebe permissão `0600`; falha de persistência restaura `.env` e estado pendente antes de reportar rejeição.
- `fix(config)`: `cameras[]` gerenciado passa a ser autoritativo inclusive vazio, e referências `env:` ausentes falham sem expor credenciais.
- `fix(mqtt)`: URL do broker aceita somente `mqtt://` e `mqtts://`, rejeitando WebSocket e aliases incompatíveis com o transporte TCP/TLS atual.
- `fix(rental)`: rejeições definitivas identificadas pelo `error.code` também saem do retry e geram feedback visual no Pico V2.
- `test(rental)`: fixtures MQTT e de presença passam a representar rental com `client_id=null` e `venue_id=null`.

## 2026-08-12

### Changed
- `fix(config)`: pull e restart regeneram `config.json` a partir do `.env` antes do recreate; falha no conversor cancela a ação.
- `refactor(rental)`: identidade técnica rental deixa cliente e venue vazios, omite `X-Client-Id` nas chamadas HMAC e envia ambos como `null` no MQTT.

### Fixed
- `docs(rental)`: requisitos de startup passam a distinguir `GN_CLIENT_ID` obrigatório em fixed e proibido em rental.

## 2026-08-08

### Added
- `feat(rental)`: modo `GN_DEVICE_MODE=rental` para captura móvel sem `GN_VENUE_ID` e registro pela rota HMAC de locações.

### Changed
- `feat(edge)`: eventos MQTT aceitam venue ausente no modo rental e erros definitivos de período/locação são descartados sem retry.
- `fix(rental)`: inicialização reforça as invariantes fixed/rental e configuração MQTT preserva `venue_id=null` de ponta a ponta.

## Unreleased

### Added
- `feat(edge)`: `GN_CLIENT_WATERMARK_ENABLED` controla a exibição da logo do cliente, mantendo a marca Grava Nóis e compatibilidade com instalações existentes.

### Changed
- `docs(edge)`: documentação do worker, arquitetura, testes e fluxo funcional passa a distinguir a marca Grava Nóis obrigatória da logo opcional do cliente nos modos HQ e light.

### Fixed
- `fix(rental)`: worker e retry normalizam o envelope oficial `{ data: { clip } }` do registro, preservando compatibilidade com o formato legado.
- `fix(edge)`: inicialização com API configurada falha cedo sem client/device/segredo HMAC, e erros definitivos de finalize rental saem do loop de retry.
- `fix(architecture)`: identidade da clean architecture agora representa `fixed`/`rental` com as mesmas invariantes do runtime legado.
- `fix(delivery)`: checkpoints deixam de persistir URL/headers assinados e carregam tamanho, SHA-256 e ETag até o finalize.
- `fix(sidecar)`: sidecars legados com `remote_finalize.status=ok` são reconhecidos como terminais durante a migração.

### Added
- Fixture versionada dos contratos legados usada pelos testes de caracterização da refatoração.
- Serviço `DeviceDiagnosticEventService` para publicar eventos MQTT assinados em `diagnostics/events`, incluindo boot, shutdown limpo, conexão e desconexão do broker.
- `boot_id`, sequência de heartbeat e contadores de reconexão MQTT no payload de presença/state para auditoria remota.
- `config.reported` e `config.state` passam a expor `last_applied_version` e `pending_version` para reconciliação remota de versão.

### Changed
- Cliente MQTT registra motivo/timestamp da última desconexão e notifica listeners internos sem interromper o pipeline de captura.
- Troubleshooting MQTT documenta diagnostico separado de DNS, TCP e handshake TLS; certificado expirado deve ser corrigido no broker sem desabilitar `CERT_REQUIRED` no edge.
- Rejeição de configuração por `config_version antiga ou já aplicada` agora é reportada via MQTT com `correlation_id`, versão local aplicada e snapshot efetivo quando disponível.

## 2026-05-02

### Fixed
- Supervisor de camera passa a reiniciar apenas o FFmpeg da camera quando o buffer fica `STALE`/`MISSING`/`UNKNOWN` de forma persistente, cobrindo o caso de processo vivo sem novos segmentos apos queda/religamento RTSP.
- Healthcheck Docker deixa de depender de `pgrep`/`procps` e passa a verificar o processo principal via Python e `/proc/1/cmdline`, evitando falso `unhealthy` em imagens slim.

## 2026-04-17

### Changed
- `DeviceEnvService`: `restart_after_apply=true` passa a solicitar `restart_container` ao runner Docker do host (`source=admin_env`), permitindo que o host regenere `config.json` antes do recreate.
- `env_to_config.sh` e `.env.example`: `VERTICAL_FORMAT` passa a default `0`, alinhado ao loader e ao `config.example.json`, evitando crop 9:16 acidental em configs geradas.
- `.env.example`: `GN_RTSP_FPS` passa a default vazio para preservar a cadencia original quando nao houver necessidade explicita de filtro `fps`.
- Documentacao de RTSP/qualidade atualizada para diferenciar `hq` passthrough, `compatible` com reencode, watermark final e tradeoffs de CRF/preset.

## 2026-04-16

### Changed
- Documentado que o token `RESTART_DOCKER` deve recriar o container via compose no host, sem pull de imagem, para reler `env_file` e aplicar alterações remotas no `.env`.
- Documentado que o token `PULL_DOCKER` executa pull e recriação por compose, preservando `runtime_config` como volume persistente.

## 2026-04-13

### Added
- Serviço MQTT `DeviceEnvService` para gerenciamento remoto de .env admin-only.
- Topicos MQTT: `env/request`, `env/desired`, `env/reported` com envelope criptografado AES-256-GCM.
- Helper `env_envelope.py` para criptografia/descriptografia de envelope de .env com HKDF-SHA256.
- Backup atomico de .env antes de sobrescrever (`.env.bak.grn.<timestamp>`).
- Escrita atomica com `chmod 600` para proteger .env.
- Suporte a `restart_after_apply` para agendar restart do container apos aplicar .env.
- Auditoria dedicada em `env_audit.log` sem valores sensiveis.
- Testes unitarios completos e testes cruzados de compatibilidade TS/Python.

### Changed
- `requirements.txt`: adicionada dependencia `cryptography==44.0.3` para AES-256-GCM e HKDF.
- `main.py`: inicializa `DeviceEnvService` junto com os demais servicos MQTT.

## 2026-04-11

### Added
- Supervisor de câmera em background com retry/backoff exponencial (5s..300s) e restart automático de FFmpeg.
- Campos `camera_status`, `last_error`, `last_error_at` e `restart_attempts` no snapshot MQTT por câmera.
- Métricas expandidas no payload MQTT: `failed_clips_count`, `upload_failed_count`, `disk_free_bytes`, `disk_total_bytes`, `storage_status`.
- Thread dedicada para processamento de mensagens MQTT (handlers desacoplados do loop Paho).
- Reconexão MQTT explícita com `reconnect_delay_set(min_delay=1, max_delay=120)`.
- Sanitização de credenciais RTSP nos logs de comando FFmpeg (`ffmpeg_*.log`).

### Changed
- **MQTT inicia antes das câmeras**: presença e heartbeat publicam status mesmo com falha total de hardware.
- Configuração remota passa a aplicar payload válido mesmo quando `config_version` é antiga, já aplicada ou menor que a pendente.
- Startup de câmera não-fatal: falha em `start_ffmpeg()` marca câmera como `UNAVAILABLE` sem abortar o processo.
- Healthcheck Docker mede liveness do processo Python em vez de FFmpeg.
- `CameraRuntime.proc` e `.segbuf` agora são opcionais (`None` quando câmera indisponível).
- Heartbeat MQTT protegido com try/except permanente; snapshot provider com fallback seguro.
- Shutdown gracioso verifica `proc` e `segbuf` antes de chamar `terminate()`/`stop()`.

### Fixed
- `env_to_config.sh`: conversor local passa a gerar o contrato atual de `config.json`, removendo campos legados `processing.mobileFormat` e `processing.watermark.preset`.
- `DeviceConfigService`: removido resíduo `processing.mobileFormat` da lista de paths que exigem restart.
- `.dockerignore`: artefatos reais de configuração runtime (`config.json`, pending/state/backup e backup local) deixam de entrar no contexto de build.
- `provisioning_server.py`: corrigida ordem de definição de `_detect_wifi_interface()` (NameError no import).

### Changed
- Documentacao passa a recomendar `GN_CONFIG_PATH=/usr/src/app/runtime_config/config.json` com diretorio de config persistente e gravavel em Docker.

## 2026-04-07

### Added
- Camada central de configuração persistente em `src/config/config_loader.py` com dataclasses tipados para todos os parâmetros operacionais não sensíveis.
- Validação de `config.json` em `src/config/config_schema.py`: tipos, ranges, enums e consistência de campos.
- `config.example.json` na raiz do projeto com todos os domínios funcionais documentados.
- `env_to_config.sh` para converter `.env` legado em `config.json` sem migrar segredos ou identidade de device.
- `DeviceConfigService` para receber `config/desired`, validar assinatura/hash/schema, persistir `config.pending.json` e reportar `config/reported`.
- `docs/specs/system/CONFIGURATION.md` descrevendo modelo de precedência, o que vai em `config.json`, o que fica em env, hot-reload vs. restart e guia de migração.
- Suporte a referência `env:VAR_NAME` no campo `rtspUrl` de câmeras para evitar credenciais RTSP em texto plano no `config.json`.
- Override de path via `GN_CONFIG_PATH` para localização customizada do `config.json`.

### Changed
- `src/config/settings.py`: `load_mqtt_config()` e `load_capture_configs()` passam a consumir o loader central; parâmetros operacionais (host MQTT, pre/post segmentos, tuning RTSP/V4L2) vêm de `config.json` → env → defaults.
- `src/video/capture.py`: parâmetros RTSP (`reencode`, `gop`, `preset`, `crf`, `fps`, `useWallclock`, `maxRetries`, `timeout`, `startupCheckSec`) e V4L2 (`framerate`, `videoSize`) lidos via loader central.
- `src/utils/time_utils.py`: `is_within_business_hours()` lê janela operacional via loader central.
- `src/utils/pico.py`: `resolve_trigger_source()` lê `triggers.source` via loader central.
- `src/workers/processing_worker.py`: `GN_WM_PRESET`, `MOBILE_FORMAT` e `VERTICAL_FORMAT` lidos via loader central.
- `main.py`: `light_mode`, `seg_time`, `max_attempts`, `max_workers`, `wm_*`, `gpio_cooldown_sec`, `debounce_ms`, `pico_trigger_token` e `gpio_pin` lidos via loader central; `DEV` permanece em env.

### Compatibility
- Instalações sem `config.json` continuam operando via env/defaults sem alteração de comportamento.
- Aliases legados (`GPIO_PIN`, `GN_RTSP_URL`, `GN_CAMERAS_JSON`, `GN_RTSP_URLS`) preservados como fallback de leitura.

## 2026-04-06

### Changed
- Sanitizacao de respostas persistidas pelo retry de upload para remover URLs assinadas de upload dos sidecars locais.
- Validacao do `device_id` usado em topicos MQTT para rejeitar separadores de nivel e wildcards sem derrubar captura/worker.
- Contagem de fila no payload MQTT passou a usar iterador sem materializar lista de arquivos.

## 2026-04-05

### Added
- Camada MQTT dedicada em `src/services/mqtt/` com cliente, presença do device e placeholders de command/control.
- Publicação opcional de `presence`, `heartbeat` e `state` para o namespace `grn/devices/{device_id}/...`.
- Novo arquivo de log dedicado `mqtt.log`.
- Novos testes `tests/test_mqtt_settings.py`, `tests/test_device_presence_service.py` e `tests/test_mqtt_commands.py`.

### Changed
- `main.py` passou a integrar o lifecycle do serviço MQTT sem acoplar na pipeline principal de captura/upload.
- `src/config/settings.py` passou a centralizar configuração MQTT e `GN_AGENT_VERSION`.
- `README.md`, specs do edge e `.env.example` foram atualizados para documentar a presença MQTT da fase 1 e o bloqueio explícito de comandos remotos.

## 2026-04-04

### Added
- Variavel `GN_WM_REL_WIDTH` para ajustar o tamanho relativo das logos no watermark sem editar codigo.
- Novo teste `tests/test_camera_watermark_integration.py` para validar captura real, highlight, crop vertical e geracao do mp4 final com watermark em modo `DEV`.

### Changed
- Fluxo vertical consolidado em `1080x1920`, com crop `9:16` antes do branding.
- Testes de mobile/vertical atualizados para refletir a nova saida final do pipeline.
- README e specs do edge atualizados com os novos controles de watermark e o fluxo de integracao real com camera.
- Teste de integracao com camera passou a gravar artefatos em pasta persistente configuravel por `GN_CAMERA_INTEGRATION_OUTPUT_DIR`.

## 2026-03-05

### Added
- Suporte a watermark duplo no worker: logo principal + `client_logo`.
- Novo script `optimze_image.py` para gerar logos otimizadas em PNG RGBA.
- Novos assets otimizados:
  - `files/replay_grava_nois_wm.png`
  - `files/client_logo_wm.png`
- Novo teste `tests/test_dual_watermark_command.py` para validar o comando ffmpeg com 2 logos.

### Changed
- Fluxo voltou a priorizar latencia do trigger: `build_highlight` permanece rapido e sem watermark.
- Watermark segue assíncrono no `ProcessingWorker` com preset mais rapido por padrao (`GN_WM_PRESET=veryfast`).
- Posicionamento das 2 logos ajustado para centro (empilhadas).
- `main.py` passou a priorizar automaticamente arquivos `_wm.png` quando existirem.
- README atualizado com o comportamento atual do watermark e uso do script de otimizacao.

## Câmeras por quadra — 2026-10-27

- Origem explícita dispositivo/câmera/quadra, vínculos administrativos com histórico e snapshots nas filas. API/migration antes do edge; sem implantação nesta entrega.


O adaptador de snapshot legado projeta explicitamente os campos escalares da watermark; layout v2 continua no snapshot do pipeline de processamento. O contrato de sidecar inclui origem de câmera/quadra também no caso legado, com vínculo desabilitado.

## 2026-12-02 — Editor compartilhado de clipe final

Editor de clipe final: composição conjunta opt-in preserva layout por câmera e faixa da arena; exige API e device com finalClipEditorVersion:1. Upload de logos normaliza transparência/proporção sem cortar arte. Ver documentação de watermarks/branding/manutenção.
