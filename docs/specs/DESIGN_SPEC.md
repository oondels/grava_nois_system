Faixas dinâmicas: o backend gera PNG por arena; o device sincroniza e aplica sem restart, preservando snapshots. Requer API/conversores compatíveis. [Contrato e validação](system/VIDEO_BRANDING.md#faixas-geradas-no-backend--atualização-dinâmica).

# DESIGN_SPEC - Grava Nois System

Recuperação de catálogo de logos por reimportação HMAC de arquivos locais íntegros,
sem alteração automática de configuração ou filas: [WATERMARK_LAYOUT](system/WATERMARK_LAYOUT.md#recuperação-de-referências-ausentes-no-catálogo).

Alinhamento com o conversor do host, buffer local e margem legada de 5 px: [CONFIGURATION](system/CONFIGURATION.md#alinhamento-com-o-provisionamento-2026-11-11).

Correção da rejeição remota de cameras[].venueId e preservação do vínculo em reinício/snapshot: [diagnóstico e compatibilidade](system/CAMERA_VENUE_ASSIGNMENTS.md#rejeição-de-camerasvenueid-na-configuração-remota).

Novos clipes fixed/rental enviam e armazenam camera_id; filas anteriores preservam o contrato original. Fixed continua exigindo vínculo câmera–quadra válido. API deve ser atualizada antes do edge.

Controle de rajadas MQTT de captura: fila persistente com envio dedicado limitado, confirmação PUBACK e redução de falhas repetidas. Arquitetura em [system/ARCHITECTURE.md](system/ARCHITECTURE.md) e atualização/teste em [system/OPERATIONS.md](system/OPERATIONS.md#eventos-de-captura-na-reconexão-mqtt).

Status em 2026-10-07: recuperação com captura parada, configuração com reinício, atualização remota de logos/layout por câmera e diagnósticos/logs implementados e validados no dispositivo piloto, conforme confirmação do responsável. Evidência e pré-requisitos: [system/MAINTENANCE.md](system/MAINTENANCE.md).

Reinício durável de configuração, recriação local e estados de falha: [system/CONFIGURATION.md](system/CONFIGURATION.md).

Editor visual e contrato proporcional de logos por câmera: [Watermarks v2](system/WATERMARK_LAYOUT.md).

Manutenção independente da captura, disponibilidade administrativa e logos gerenciadas: [system/MAINTENANCE.md](system/MAINTENANCE.md).

## Modo rental

O mesmo pipeline edge opera em `fixed` ou `rental`. O modo rental remove a dependência de venue e usa o endpoint de metadata específico; veja `system/CONFIGURATION.md`, `PIPELINE.md` e `BUSINESS_RULES.md`.
Na configuração remota MQTT, o modo rental envia `client_id=null` e `venue_id=null`; a API resolve o cliente pelo contrato temporal.
Registro inicial e retry compartilham a mesma normalização do envelope de clipe; rejeições definitivas no finalize encerram o item local em vez de reiniciar o ciclo.
A identidade da clean architecture aplica as mesmas invariantes: `fixed` exige venue e `rental` exige venue ausente. Checkpoints de delivery nunca persistem credenciais temporárias da URL assinada.
O probe `python -m src.cli.rental_compat_probe` confirma, sem iniciar o pipeline, o contrato rental tenantless e a versão declarada em `GN_AGENT_VERSION`.
Quando `config.json` contém `cameras`, o array gerenciado é autoritativo inclusive vazio; fontes legadas só participam quando o campo está ausente.
Câmeras gerenciadas sem URL RTSP resolvível são ignoradas com aviso, preservando o startup e os serviços MQTT mesmo sem câmeras; `GN_CAMERAS_JSON` inválido também não aborta o runtime. Recuperação após corrigir a configuração exige reinício/recriação da captura. Contrato em `system/CONFIGURATION.md`.
Comandos administrativos invasivos permanecem opt-in, validam HMAC, expiração, identidade e idempotência, e só escrevem intents para o runner do host. A allowlist cobre restart/recreate do container, pull da imagem configurada, reboot e troca segura de Wi-Fi.
O estado operacional aceito por `config.desired` também é persistido no `.env` gerenciado antes do report. A ação opcional `restart_after_apply` participa do HMAC e só solicita recreate após essa persistência.

Aplicação e confirmação de `.env`/configuração admin, inclusive reinício manual e Pico: [system/CONFIGURATION.md](./system/CONFIGURATION.md#gerenciamento-remoto-de-env-via-admin). Arquivo salvo e pedido enfileirado não comprovam novo runtime; a auditoria de conexão compara `boot_id`.
Retenção local: backups do `.env` têm limite conjunto de cinco cópias/30 dias; falhas terminais do worker legado vencem em 30 dias; somente manifestos v3 finalizados e limpos vencem em 30 dias. Detalhes de recuperação, outbox e inspeção estão em [system/OPERATIONS.md](./system/OPERATIONS.md#retenção-e-inspeção-de-disco) e [system/PIPELINE.md](./system/PIPELINE.md).
No modo rental, falhas de envio preservam o artefato processado em `rental_clips_generated/{rentalId}`. Reconexão não inicia upload: somente comando MQTT HMAC do backend; expiração ou cancelamento remove o par vídeo/sidecar.

## Processamento diferido em fixed

O edge inclui pipeline v3 opt-in, separado do legado: preservação no clique, mídia agendada, upload/finalização com checkpoints e telemetria com ACK aplicativo. Desligado por padrão; API/app implementados, liberação condicionada à homologação integrada e hardware. Contrato em [system/DEFERRED_PROCESSING.md](./system/DEFERRED_PROCESSING.md). Rental não participa desta ativação.

Controle administrativo v2, assinaturas, idempotência, ACK e migração do runner: [system/DEVICE_RELIABILITY.md](./system/DEVICE_RELIABILITY.md).

## 1. Overview

`grava_nois_system` é o software edge de captura e upload do ecossistema Grava Nóis. Esta spec é a entrada principal para lookup por code agents e auditoria técnica.

Novos clipes normais usam Grava Nóis no topo esquerdo, arena no topo direito e patrocinadores sobrepostos nos 13,89% inferiores do quadro, sem aumentar a resolução nem recortar/redimensionar a câmera. Modo leve não aplica marcas nem thumbnail local; normal gera JPEG do arquivo final. Filas anteriores preservam snapshots. Contrato e configuração por cliente/quadra: [VIDEO_BRANDING](system/VIDEO_BRANDING.md).

O Pico possui modelos V1 legado e V2 operacional separados. O contrato de pinagem, gestos, LEDs e protocolo está em [`docs/PICO_MODELS.md`](../PICO_MODELS.md); regras e configuração ficam em `system/BUSINESS_RULES.md` e `system/CONFIGURATION.md`.

No V2, a polaridade eletrica e configuravel por LED no firmware, com padrao ativo em nivel alto; estados logicos e protocolo serial permanecem iguais. Circuitos ativos em nivel baixo exigem ajuste das constantes antes de instalar `main.py` no Pico.

Objetivo desta estrutura:

- localizar rapidamente a área correta do edge;
- evitar abrir `main.py` e o pipeline inteiro sem necessidade;
- separar bootstrap, pipeline, regras locais e integrações externas.

## 2. Spec Navigation

Use este arquivo como índice. Para detalhes, abra apenas a spec especializada relevante para a task.

- Edge lookup: [docs/specs/system/README.md](./system/README.md)
- Arquitetura e módulos internos: [docs/specs/system/ARCHITECTURE.md](./system/ARCHITECTURE.md)
- Pipeline de captura até upload: [docs/specs/system/PIPELINE.md](./system/PIPELINE.md)
- Configuração operacional e remota: [docs/specs/system/CONFIGURATION.md](./system/CONFIGURATION.md)
- Regras operacionais e de segurança local: [docs/specs/system/BUSINESS_RULES.md](./system/BUSINESS_RULES.md)
- Integrações externas e configuração: [docs/specs/system/INTEGRATIONS.md](./system/INTEGRATIONS.md)
- Operação, testes e cautelas: [docs/specs/system/OPERATIONS.md](./system/OPERATIONS.md)

## 3. Suggested Reading Order

Para manutenção geral:

1. [docs/specs/system/README.md](./system/README.md)
2. [docs/specs/system/ARCHITECTURE.md](./system/ARCHITECTURE.md)
3. [docs/specs/system/CONFIGURATION.md](./system/CONFIGURATION.md) quando a task tocar config, env, MQTT ou deploy
4. A spec especializada da área impactada

Para tasks por assunto:

- captura, buffer, ffmpeg, highlights: [docs/specs/system/PIPELINE.md](./system/PIPELINE.md) e [docs/specs/system/ARCHITECTURE.md](./system/ARCHITECTURE.md)
- trigger, GPIO, Pico, janela horária: [docs/specs/system/BUSINESS_RULES.md](./system/BUSINESS_RULES.md) e [docs/specs/system/PIPELINE.md](./system/PIPELINE.md)
- upload, HMAC, API, retry policy: [docs/specs/system/INTEGRATIONS.md](./system/INTEGRATIONS.md) e [docs/specs/system/BUSINESS_RULES.md](./system/BUSINESS_RULES.md)
- MQTT, presença, heartbeat e futuro command/control: [docs/specs/system/ARCHITECTURE.md](./system/ARCHITECTURE.md), [docs/specs/system/INTEGRATIONS.md](./system/INTEGRATIONS.md) e [docs/specs/system/BUSINESS_RULES.md](./system/BUSINESS_RULES.md)
- worker, sidecar, fila, falhas, reprocessamento: [docs/specs/system/PIPELINE.md](./system/PIPELINE.md) e [docs/specs/system/OPERATIONS.md](./system/OPERATIONS.md)
- configuração e deploy do edge: [docs/specs/system/CONFIGURATION.md](./system/CONFIGURATION.md), [docs/specs/system/INTEGRATIONS.md](./system/INTEGRATIONS.md) e [docs/specs/system/OPERATIONS.md](./system/OPERATIONS.md)

## 4. Source-of-Truth Rule

As specs são lookup e compressão de contexto. A fonte de verdade final continua sendo:

1. código fonte;
2. testes;
3. estas specs.

Quando houver divergência, a spec deve ser atualizada para refletir o comportamento real do edge.

Novas capturas fixed exigem vínculo câmera–quadra, inclusive na quadra principal; cadastrar antes de iniciar a captura. Câmeras em quadras distintas do mesmo cliente: [contrato e rollout](system/CAMERA_VENUE_ASSIGNMENTS.md).

Editor final compartilhado: modo opt-in layout_with_footer_v1 combina caixas v2 com faixa; snapshots anteriores preservados. Consulte specs de watermark/branding para implantação e limites de upload.

Fundo preto ou branco por logo/câmera no editor compartilhado: `backgroundOpacity` separado
da opacidade da imagem, padrão preto transparente; `logoBackgroundVersion:1`
para opacidade e `logoBackgroundColorVersion:1` para escolha da cor.
[Contrato e compatibilidade](system/WATERMARK_LAYOUT.md#fundo-preto-independente-por-logo).
