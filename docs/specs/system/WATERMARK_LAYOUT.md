O inventário inclui capacidade opcional `brandingVersion:1` para [faixas geradas no backend](VIDEO_BRANDING.md#faixas-geradas-no-backend--atualização-dinâmica). Layout v2 continua compatível.

# Watermarks proporcionais v2 e compatibilidade

Novos clipes seguem [VIDEO_BRANDING](VIDEO_BRANDING.md). Este documento descreve o
contrato v2 preservado para sincronização de assets e snapshots anteriores. Com `compositionMode=layout_with_footer_v1`, as coordenadas controlam a composição
conjunta e seu fundo. Sem esse modo, permanece a composição anterior; os três assets
podem ser referenciados explicitamente por `catalog:slot` na configuração local de branding.

Atualização remota de logos/imagens e ajuste de posicionamento e dimensionamento pelo layout da câmera implementados e validados no dispositivo piloto, conforme confirmação do responsável em 2026-10-07. Registro conjunto de validação: [MAINTENANCE.md](MAINTENANCE.md).

## Runtime

`src/config/watermark_layout.py` valida o contrato e calcula geometria. `src/services/watermark_catalog.py` importa os três arquivos conhecidos do fluxo legado, publica inventário assinado, baixa imagens por UUID e verifica SHA-256/dimensões. A sincronização sondará até três segmentos TS completos recentes por câmera, ignorando o mais novo que ainda pode estar sendo escrito.

As imagens ficam em `files/client-versions/<sha256>.png`, no volume correspondente a `/opt/.grn/files` do host. Escrita usa arquivo temporário, fsync e replace; symlinks são rejeitados. Downloads precedem qualquer promoção de configuração. A restauração de configuração pendente verifica os arquivos locais novamente, sem depender da rede no boot.

A fila limitada do serviço de configuração executa transferências fora do callback de rede MQTT. O worker imediato salva atomicamente `watermark_snapshot` no sidecar antes de processar; retries reutilizam esse snapshot. O modo diferido usa a política por câmera e copia assets para o job, preservando trabalhos admitidos antes de uma mudança.

`add_image_watermark` compõe filtros FFmpeg independentes por slot, com escala contain e multiplicação do canal alpha pela opacidade. O crop vertical antecede os overlays e usa dimensões pares explícitas. Sem layout v2, o processamento legado continua com os três PNGs e seus fatores de escala anteriores. Na etapa de encode, caminhos de imagens do cliente que já não existem são omitidos com aviso, preservando as demais logos e os índices de entrada FFmpeg; a imagem institucional permanece obrigatória. Isso não relaxa a validação de integridade nem a preparação de assets/snapshots v2 anteriores ao encode.

## Configuração e operação

### Recuperação de referências ausentes no catálogo

Se publicar o inventário retornar HTTP 404 com a mensagem exata
`watermark_asset_not_found`, o edge verifica todos os arquivos do layout ativo em
`client-versions` (SHA-256, dimensões, PNG, tamanho e ausência de symlinks) antes
de reimportá-los pelos endpoints HMAC existentes. Cada importação pertence ao
device autenticado, sem consultar ou reutilizar o cadastro de outro device.
Só aceita novas referências com o mesmo hash/dimensões e tenta publicar novamente
uma vez por sincronização. Outros erros HTTP, inclusive 404 de rota, não iniciam
essa recuperação. Logs HTTP mostram apenas status e motivo permitido, sem corpo,
URL ou credenciais. Falhas locais continuam com diagnóstico genérico.

O inventário recuperado não altera config.json, .env, geometria, arquivos ou filas.
O frontend compatível troca apenas IDs de imagens idênticas no rascunho; o admin
precisa salvar o layout com versão esperada e aguardar o report de aplicação.
Até salvar, uma nova sincronização pode repetir a importação, deduplicada pela API.
Referências ausentes com arquivo local perdido/corrompido requerem recuperação
assistida; não se substitui silenciosamente por uma logo legada. Faixas geradas
pela API continuam seguindo a reconciliação por arena, separada deste inventário.

Publicar frontend e edge compatíveis, sincronizar, conferir a prévia e salvar.
Sem novos endpoints, migrations ou campos de configuração. O retorno ao edge
anterior não interpreta dados novos, mas volta a falhar na recuperação de catálogo.
Validação local com HTTP/arquivos sintéticos não comprova aplicação em produção.

- `GN_WATERMARK_LAYOUT_JSON`: JSON compacto gerenciado pelo fluxo remoto; não preencher manualmente para ativar a funcionalidade pela primeira vez.
- `GN_CLIENT_WATERMARK_ENABLED`: chave global; persistida junto ao layout. O conversor usa seu valor ao reconstruir o JSON. Alteração manual de `.env` segue o fluxo habitual de aplicação/recriação.
- `GN_API_BASE`: endereço acessível pelo container. HTTPS por padrão; somente no laboratório, `GN_MAINTENANCE_ALLOW_INSECURE_HTTP=1` permite HTTP e é recusado com `NODE_ENV=production`.
- `DEVICE_ID`/`DEVICE_SECRET`: identidade HMAC existente. Não registrar credenciais em logs.

Não apagar `client-versions` enquanto houver config ou clipes referenciando essas imagens. Não há expurgo automático local novo nesta entrega. Os conversores do edge e provisionador preservam layout/master após recreate. Deploy exige API/migration compatíveis e volume gravável de imagens.

Testes: `python -m unittest tests.test_watermark_layout tests.test_device_config_service tests.test_dual_watermark_command tests.test_deferred_recovery tests.test_env_to_config_cli`. O teste de pixels usa FFmpeg real sobre conteúdo sintético em 720p, 1080p, 4:3 e crop vertical, tolerância de 1 pixel nas bordas e 4 níveis na intensidade. Isso não substitui piloto com câmera física.

## Contrato geométrico v2

`processing.watermark.layout` é uma extensão opcional da configuração operacional existente. Sem ela, permanece o comportamento legado. Há três slots fixos: `institutional`, `clientBottom` e `clientTop`. As imagens são compartilhadas por device; cada câmera possui posição, tamanho, opacidade e habilitação independentes.

- `version: 2`, `clientEnabled: boolean` (chave global das logos do cliente).
- `assets`: os três slots referenciam `{id, sha256, width, height}`; os dois slots do cliente admitem `null` quando desabilitados. A imagem institucional é protegida.
- `default`: disposição-base para novas câmeras; `cameras`: mapa por ID com overrides completos.
- Cada disposição contém os três slots, cada um com `{enabled, x, y, width, height, opacity, backgroundOpacity?, backgroundColor?}`. Coordenadas e dimensões são frações de 0 a 1 do **frame final**, origem no canto superior esquerdo; tamanho positivo e opacidade entre 0 e 1.
- A imagem usa `contain`, centralizada no retângulo, preservando sua proporção e transparência. Não há rotação nem recorte da imagem; o fundo opcional ocupa a caixa inteira.
- Retângulos habilitados não podem se sobrepor, incluindo margens transparentes; encostar é permitido. A validação continua ativa com `clientEnabled=false`. A institucional permanece habilitada com opacidade positiva.
- O frame usa dimensões observadas da câmera. Em vertical, largura = `max(2, floor(min(W,H*9/16)/2)*2)` e altura = `floor(H/2)*2`. Sem dimensões de câmera ativa, o primeiro salvamento é bloqueado.
- Conversão para pixels: início arredondado para dentro (`ceil`), fim para dentro (`floor`), escala `min(boxWidth/imageWidth, boxHeight/imageHeight)`, imagem com dimensões inteiras arredondadas para baixo e centralizada. Imagens menores que um pixel na resolução conhecida são inválidas. Mudança extrema para resolução inferior pode exigir novo ajuste.

## Aplicação e compatibilidade

O layout usa o fluxo existente de configuração: versão esperada, desired/reported, hash, HMAC, expiração e confirmação do device. Envio HTTP aceito não significa aplicado. O edge prepara todos os assets imutáveis, verifica SHA-256 e dimensões, persiste configuração e `.env` e aplica sem reiniciar quando apenas o watermark muda. Falhas de download/integridade preservam a configuração anterior. Clipes com snapshot já criado mantêm sua disposição; clipes diferidos mantêm a política congelada na admissão.

O inventário assinado anuncia `layoutVersion=2`, imagens e dimensões observadas. A sincronização existente solicita esse inventário; ela requer captura conectada e acesso HTTP do container à API. Devices antigos continuam com logos legadas. Depois de v2 ativo, a operação legada `update_client_watermark` é recusada pela API. Não remover a extensão nem fazer downgrade do edge enquanto houver configuração/clipes v2.

<a id="fundo-preto-independente-por-logo"></a>

## Fundo independente por logo

O editor administrativo oferece **Opacidade do fundo (%)** para cada slot,
inclusive Grava Nóis. `backgroundOpacity` é opcional, de 0 a 1: ausente ou `0`
mantém transparência; `1` cobre totalmente a cena atrás da caixa. `opacity`
continua controlando somente os pixels da logo. O fundo preenche a caixa inteira,
incluindo áreas transparentes do PNG e o espaço livre do contain; acompanha X/Y,
largura e altura, sem esticar ou recortar a arte. O fundo da faixa é independente.
O arquivo institucional permanece protegido e sua logo deve continuar visível.

**Cor do fundo** permite selecionar **Preto** ou **Branco** para cada logo/câmera.
`backgroundColor` é opcional e aceita somente `black` ou `white`; ausente equivale
a `black`. Escolher a cor não muda a opacidade: para enxergar o fundo, ajuste
`backgroundOpacity` acima de zero. A prévia usa a mesma cor e alpha do renderer.
A cor participa da cópia entre câmeras, rascunhos e snapshots; restaurar volta ao
padrão preto transparente. O fundo da faixa de patrocinadores não é alterado.

O valor pertence ao layout-base ou à disposição da câmera, participa da cópia de
layout e fica congelado no snapshot do clipe. Uma logo desativada (ou cliente
com master desligado) também não desenha seu fundo. Asset opcional inválido é
omitido junto com o fundo; a marca obrigatória mantém a política de erro existente.
Restaurar a disposição inicial remove o fundo, voltando ao padrão transparente.

Exemplo de um slot dentro de `layout.cameras.<cameraId>` ou `layout.default`:

```json
{"enabled":true,"x":0.02,"y":0.02,"width":0.25,"height":0.12,"opacity":1,"backgroundOpacity":1,"backgroundColor":"white"}
```

Exige `compositionMode=layout_with_footer_v1` e capacidade autenticada
`logoBackgroundVersion:1`, além de `finalClipEditorVersion:1`. A interface desabilita
o campo sem essa capacidade; a API rejeita o campo, inclusive zero explícito, em
dispositivos antigos. Não se injeta o campo em configurações legadas. Não há nova
migration, asset, endpoint ou renderização de faixa a cada ajuste.

A escolha de cor exige também capacidade autenticada `logoBackgroundColorVersion:1`.
Devices que anunciam somente `logoBackgroundVersion:1` continuam editando a
opacidade do fundo preto, sem receber `backgroundColor`. A API rejeita qualquer
cor explícita nesses devices (inclusive `black`, que validadores antigos não
aceitam). O renderer valida a lista fechada antes de montar o filtro FFmpeg.

Atualizar **API → system → frontend**, depois sincronizar o editor. O report
confirma a aplicação; HTTP aceito não basta. Configuração só de watermark mantém
a aplicação dinâmica existente. Snapshots e clipes prontos não são reescritos;
não fazer downgrade com configurações ou filas contendo o novo campo. Para uma
reversão, primeiro promover uma configuração sem o campo (opacidade zero ainda
é incompatível com validadores antigos) e concluir as filas novas. Ao retornar
somente à versão que aceita fundo preto, remover `backgroundColor` e finalizar
os snapshots com cor antes de trocar o binário.

Validação local: testes de edição, cópia, rascunho, capacidade e limites; FFmpeg
com clipes sintéticos horizontais/verticais, alpha do PNG, fundos preto/branco em 0/50/100%, áudio
e duração. Não substitui homologação no dispositivo físico.
