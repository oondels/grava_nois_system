# Origem por câmera e quadra

O contrato cruzado está em `grava_nois_api/docs/specs/backend/CAMERA_VENUE_ASSIGNMENTS.md`
no workspace. Dispositivos fixos podem usar `cameras[].venueId` para quadras do mesmo
cliente, após cadastro administrativo na API. Não usar esse campo em rental.

A configuração legada sem venueId mantém a quadra principal. Quando presente,
venueId deve ser UUID; é levado a CaptureConfig e preservado no enqueue imediato e
na admissão diferida. Sidecar/manifesto guarda camera_id, capture_venue_id e
camera_assignment_enabled. Não reconstruir esses campos pela configuração atual.

Worker e retry escolhem a quadra do snapshot; API client assina a rota dessa quadra.
Gateway diferido mantém identidade principal para detectar troca de equipamento,
mas envia capture_venue_id como venue_id da ingestão e camera_id conforme as flags
de origem descritas abaixo.
Importação para v3 preserva os campos do sidecar; jobs antigos usam rota legada.
Eventos v2 de jobs mapeados carregam capture_venue_id; envelope, assinatura, ACK,
status agregado e manutenção mantêm a quadra principal.

Trocas exigem parar captura e confirmar configuração antes de alterar o cadastro;
retomar só com configuração da nova quadra. Capturas preservadas antes do corte
continuam entregáveis. Não voltar a binário antigo com pendências mapeadas, mesmo
em manifestos v3: versões antigas ignoram o snapshot da quadra.

Aplicar migration/API primeiro, depois edge e configuração. Testes isolados cobrem
snapshot imediato, reinício diferido e configuração de duas câmeras; validar também
o piloto físico antes de produção. Não há migration ou operação física nesta entrega.

## Identificação obrigatória em novos clipes

Novas capturas do edge persistem `camera_metadata_enabled=true`, separadamente de
`camera_assignment_enabled`. Worker, retry e gateway enviam a câmera quando qualquer
uma dessas flags estiver ativa. Sem ambas, a fila antiga conserva o payload legado,
mesmo que contenha camera_id local; não enriquecer reservas remotas antigas.
Importação para v3 e armazenamento rental offline preservam o snapshot e as flags.
Fixed sem cameras[].venueId envia a quadra principal preservada na captura e exige
vínculo válido também nessa quadra. Não cadastrar vínculos automaticamente.

Rental aceita camera_id opcional (string não vazia, até 120 caracteres), sem vínculo
com quadra, e persiste camera_id e capture_device_id autenticado. Deduplicação com
origem divergente retorna 409 capture_origin_conflict, inclusive câmera ausente em
uma reserva identificada. Clientes antigos continuam aceitos sem câmera; não há
backfill. HMAC, contrato temporal, acesso e retenção permanecem obrigatórios.

Disponibilizar API antes do edge e cadastrar vínculos fixed antes de ativar novas
capturas. Colunas existentes são reutilizadas; nenhuma migration foi executada.
Validação isolada com doubles não comprova persistência em produção ou hardware.

Validação em 2026-11-04: 102 testes direcionados aprovados: worker, retry, gateway diferido, recuperação, rental, persistência e caracterização. Testes isolados, sem serviços reais.

## Diagnóstico operacional de camera_venue_mismatch

Um 403 com essa mensagem exige comparar o snapshot original (`camera_id`,
`capture_venue_id` e instante enviado como `captured_at`) com o histórico da API.
O worker imediato/retry usa `created_at` do sidecar como `captured_at`; não use a
hora do retry para reconstruir a origem. Confira também o relógio do equipamento.
Novos clipes incluem câmera mesmo sem `cameras[].venueId`: nesse caso, o vínculo
com a quadra principal também precisa existir antes da captura.

O cadastro é administrativo na API, por GET/PUT de
`/admin/devices/:deviceId/cameras` (PUT acrescenta `/:cameraId`), usando a identidade
técnica do equipamento e o ID exato da câmera. Configurar RTSP não cria esse vínculo.
O procedimento e os limites temporais estão no contrato cruzado indicado no início.
Pause capturas para alterar vínculos, confirme configuração e cadastro e só então
retome e teste um clipe novo. Cadastro atual não corrige automaticamente capturas
anteriores; preserve pendências e seus timestamps para reconciliação separada.
Não desabilite o envio de `camera_id` nem edite o snapshot para contornar o 403.


## Rejeição de cameras[].venueId na configuração remota

A mensagem `cameras[].venueId não é permitido` pode vir da allowlist do receptor MQTT em `DeviceConfigService`. Foi reproduzida localmente: o schema de arquivo já aceitava UUID por câmera, mas a allowlist remota omitia venueId. O snapshot reportado e a conversão da configuração para o arquivo operacional também omitiam esse campo.

A correção mantém venueId na allowlist, no snapshot, em `GN_CAMERAS_JSON` como venue_id e na regeneração de config.json. O conversor também reconhece venueId nesse JSON. A leitura legada preserva o vínculo e ignora câmera com UUID inválido, sem fallback silencioso para a quadra principal. Ausência do campo mantém o contrato anterior. Rental continua rejeitando atribuição de quadra por câmera na configuração remota.

A assinatura, hash, expiração e identidade do envelope continuam obrigatórios. O venue_id principal do envelope não muda; venueId da câmera não altera o cliente/dispositivo. A API continua responsável por validar o vínculo cadastrado no mesmo cliente. Troca de câmera/quadra ainda exige aplicação com reinício quando indicado; aceitar o cadastro não confirma novo runtime.

### Recuperar após a rejeição

1. Confira a configuração reportada e a última aplicação confirmada. A versão rejeitada não comprova pausa nem ativação; preserve uma pausa já confirmada.
2. Solicite a atualização da imagem do edge que contém esta correção pelos procedimentos autorizados de manutenção. Preserve runtime_config, credenciais e filas; atualizar apenas API/frontend ou apenas reiniciar a imagem antiga não corrige a allowlist.
3. Após confirmar o novo runtime, sincronize a configuração pelo painel e confira os vínculos salvos. Reenvie a configuração conferida em nova versão pelos controles existentes; não remova venueId para contornar a validação.
4. Se houver pending_restart, conclua o reinício e aguarde applied e o snapshot com a quadra correta em cada câmera.
5. Valide clipes novos por quadra no Arena. Preserve vídeos antigos, pendências e timestamps originais.

Se o painel ainda bloquear a preparação por divergência de estado, solicite reconciliação antes de retomar; não contorne os guards. API compatível deve preceder o edge e o frontend; configuração multicâmera só deve ser enviada após o edge corrigido estar disponível. Não há nova migration nem mudança de schema_version nesta correção. Rollback para imagem que perde venueId é incompatível com capturas/pendências já mapeadas.

Os testes usam MQTT falso, arquivos temporários e conversão local com ambiente isolado. Reproduzir o erro e validar o código não confirma qual imagem está instalada nem atualiza o dispositivo real.


Validação local da correção em 2026-11-06: os dois testes de aceitação remota/regeneração falharam antes da alteração, incluindo a mesma mensagem de rejeição reportada. Após a correção, 89 testes isolados passaram nos arquivos device_config_service, managed_camera_config, env_to_config_cli, configuration_snapshot, camera_config_startup, config_restart, camera_venue_delivery, worker_multi_camera e retry_upload. A validação cobre também UUID inválido, campos desconhecidos/sensíveis, rental, hash, expiração, aplicação pendente e preservação da origem. Nenhuma atualização de imagem ou operação em equipamento foi executada.

O conversor instalado no host também precisa preservar `venue_id`/`venueId`.
A primeira promoção pendente pode esconder uma cópia antiga do conversor; validar
uma segunda recriação sem pendência. O teste cruzado com `grava_nois_config` cobre
esse caso, sem executar Docker ou operar câmeras. Atualização de host/edge:
[CONFIGURATION.md](CONFIGURATION.md#alinhamento-com-o-provisionamento-2026-11-11).
