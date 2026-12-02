# Identidade visual do replay

## Contrato novo e compatibilidade

Novos clipes normais usam Grava Nóis no canto superior esquerdo, logo da arena no
superior direito e uma arte consolidada de patrocinadores no rodapé. A composição
é gravada no MP4 enviado; reprodução e download usam esses mesmos bytes.

O quadro da câmera mantém suas dimensões: sem crop, resize do jogo ou resolução
fixa. `ffprobe` determina largura/altura. O rodapé é **sobreposto dentro do quadro**,
com altura padrão de `80/576` (aproximadamente 13,89%), conforme a referência
analisada em 1024 × 576: faixa entre y=496 e y=575, ocupando toda a largura.
Não se adiciona altura. A faixa cobre a parte inferior da cena, como na referência.
Fontes com dimensões ímpares recebem no máximo 1 pixel de alinhamento para H.264
4:2:0; vídeos usuais com dimensões pares mantêm exatamente largura e altura.
Sem patrocinadores válidos não há faixa nem cobertura da imagem nessa região.
As logos superiores usam até 20% da largura e 12% da altura, com margem de 2%
da menor dimensão e placa branca para contraste.

A primeira implementação acrescentava uma borda abaixo da imagem. Essa opção
foi substituída por solicitação do usuário após análise do vídeo de referência.
Não se reduz a cena para abrir espaço: somente a área ocupada pela faixa é coberta.
`VERTICAL_FORMAT` não recorta clipes novos neste fluxo. Fontes já verticais
continuam verticais.

- Normal: uma passagem H.264, `hqCrf`/`hqPreset`, áudio copiado, timestamps/fps
  preservados; thumbnail local extraída do vídeo final, no meio do clipe.
- Leve: cópia byte a byte do highlight concatenado, sem branding, crop ou JPEG
  local. O perfil RTSP de captura continua sendo o existente; isso não significa
  ausência de encode na captura.
- DEV: processamento local normal/leve e preservação dos artefatos, sem registro,
  PUT ou finalize. Não é um bloqueio global de rede de todos os serviços do app.
- Pendências com `watermark_snapshot` v2 ou políticas diferidas antigas mantêm
  layout/crop já congelados. Arquivos finais prontos são reutilizados; atualizar
  software/configuração não recompõe vídeos históricos.

Antes desta mudança, ambos os modos aplicavam watermark, o institucional ficava
no rodapé central horizontal/topo central vertical e o worker imediato não gerava
thumbnail local. O helper legado permanece apenas para compatibilidade e testes.

## Configuração local por cliente e quadra

`GN_VIDEO_BRANDING_JSON` é JSON local de até 64 KiB, versão 1, configurado no env
do processo pelo administrador. Usa o mecanismo de ambiente existente; não é um
novo campo do snapshot MQTT nem do editor v2. Aplicação/recriação do ambiente é
necessária. O conversor não precisa incluí-lo no JSON operacional. Não adicionar
esse campo ao payload remoto sem evoluir também os contratos API/host.

Exemplo (substituir IDs e arquivos pelos reais):

```json
{
  "version": 1,
  "clientId": "11111111-1111-4111-8111-111111111111",
  "default": {
    "arena": "arena-oficial.png",
    "sponsors": "patrocinadores-oficiais.png",
    "options": {
      "margin": 0.02,
      "logoWidth": 0.20,
      "logoHeight": 0.12,
      "footerHeight": 0.1388888888888889,
      "footerPadding": 0.0,
      "background": "181818",
      "logoBackground": "ffffff",
      "backgroundOpacity": 0.85,
      "footerOpacity": 1.0,
      "logoOpacity": 1.0
    }
  },
  "venues": {
    "22222222-2222-4222-8222-222222222222": {
      "arena": "arena-oficial.png",
      "sponsors": "patrocinadores-quadra-2.png"
    }
  }
}
```

Salvar como uma única linha JSON no valor do env. `default` pertence exclusivamente
ao `clientId` declarado. Até 128 overrides de quadra (`venueId`); cada override
substitui integralmente a seleção default, evitando herdar patrocinadores de outra
quadra. Câmeras usam `capture_venue_id` congelado no sidecar ou o vínculo admitido no
job diferido, não posição/nome da câmera. Uma arena que cobre várias quadras pode
usar o mesmo default. Cliente diferente, identidade desconhecida ou rental sem
tenant não recebem marcas de cliente. Não há consulta à API durante composição.

Referências são PNGs relativos à pasta da marca institucional (`files/` por
padrão), sem URLs, caminhos absolutos, traversal ou symlinks. `institutional` é
opcional: na ausência usa `replay_grava_nois_wm.png` selecionado pelo bootstrap,
com fallback oficial `replay_grava_nois.png`. Ausência da configuração inteira
produz apenas a marca oficial no topo esquerdo; não atribui as antigas logos de
cliente a uma arena por inferência.

Também aceita `catalog:institutional`, `catalog:clientTop` e `catalog:clientBottom`
para reutilizar PNGs já sincronizados pelo catálogo v2 do device. Por exemplo,
`arena: "catalog:clientTop"` e `sponsors: "catalog:clientBottom"`, **somente depois
de configurar os respectivos assets oficiais**. O catálogo atual compartilha
três assets por device; assets distintos por quadra podem ser provisionados como
arquivos locais. Não há sincronização automática do branding público da Arena.
As coordenadas do editor v2 não governam este novo layout. A primeira entrega local não alterou a API. O frontend recebeu ajuste de `cover` para `contain`
no player/poster/thumbnail, para não recortar o rodapé. A edição remota de patrocinadores usa o perfil por arena descrito abaixo.

`GN_CLIENT_WATERMARK_ENABLED=0` omite arena e patrocinadores. Não omite a marca
institucional no modo normal. Não modifica snapshots de clipes já admitidos.

## Arte, limites e erros

Uma faixa consolidada mantém ordem, espaçamento e identidade dos patrocinadores
na própria arte. Evita N entradas de FFmpeg e a montagem de logos no device.
Recomenda-se até 4 marcas legíveis por arte; esse número é editorial, pois o edge
não interpreta quantas marcas existem nos pixels. A implementação aceita somente
uma arte, nunca uma lista sem limite. O espaçamento interno é definido no arquivo;
`footerPadding` controla a margem externa. Todos os PNGs usam contain, sem distorção
ou recorte, preservando alpha. Marcas muito altas/largas cabem na caixa e deixam
espaço livre. A faixa não é esticada para preencher proporções incompatíveis.

Limites por arquivo: PNG estático (APNG rejeitado), até 2 MiB, lados de 1 a 4096 px e até 4.194.304 pixels.
Novas revisões passam por decode FFmpeg com timeout, não apenas inspeção do header.
Até três imagens por vídeo. Referência opcional ausente/inválida é omitida com aviso
sem bytes, credenciais ou nomes de clientes no log; ausência de arena deixa o canto
direito livre; ausência de patrocinadores remove o rodapé. Marca institucional
inválida é erro obrigatório e usa retry/falha existente, preservando a origem.
Configuração JSON inválida também falha explicitamente; não deve ser usada para
silenciar branding. Corrigir configuração antes de liberar o device.

Limites proporcionais: margem 0,5–5%; largura de logo 5–35%; altura 3–20%; rodapé
5–25%; padding 0–2%; opacidade das placas superiores 50–100%, de imagem 10–100%.
`footerOpacity` aceita 0–1 e vale 1 por padrão: fundo opaco como na referência.
Valores menores misturam a cor com a cena sob o rodapé. Cores em RGB hexadecimal.

## Persistência e custo

O imediato grava `media_policy` atomicamente antes do encode, com modo, qualidade,
seleção e SHA-256 dos PNGs. O diferido grava `media_policy_version=1` e `branding`
na política, mantendo cópia dos assets no job. `branding.version=2` identifica
o rodapé sobreposto. Snapshots `branding.version=1` mantêm a borda externa anterior,
sem alterar retries; a versão 1 do JSON de configuração local não muda. Novos arquivos locais entram no
catálogo existente `files/client-versions/<sha256>.png`; mudar uma logo não sobrescreve
uma revisão em uso. A promoção de novas revisões por branding recusa crescimento
além de 128 PNGs ou 64 MiB no catálogo. Não há exclusão automática: liberar espaço
exige conferir referências de configurações e filas. Esse limite não modifica o
sincronizador remoto preexistente, que possui seu próprio ciclo operacional.

Não há cache raster de overlays por resolução. Três imagens estáticas alimentam
scale/overlay em uma única passagem; não são geradas artes intermediárias por clipe.
Uma cache de verificação em memória mantém até 64 hashes, sem pixels. Resolução
nova recalcula geometria; bytes novos invalidam a verificação por hash. Threads de
encode/filtros são limitadas a 1; locks, janelas e consumidores existentes continuam
responsáveis pela concorrência. Custo real depende do hardware e da cena.

Reenvios usam o MP4 final, incluindo pendências fora de `queue_raw`, sem duplicar
logos. SHA-256 persistido divergente bloqueia o processamento. Tamanho, dimensões,
duração e hash de ingestão vêm do arquivo final; `meta.size_bytes` descreve esse
arquivo e finalize continua enviando tamanho/hash para validação no storage.
HMAC, metadata → PUT S3 → finalize e regras fixed/rental são preservados.

O JPEG local acompanha a pendência e é apagado com o clipe no sucesso/expiração
terminal. Ele não é enviado por um endpoint novo. A entrega/associação de thumbnail
ao app depende do fluxo de nuvem existente, mantido sem alterações por decisão do
usuário; não se presume que esteja implantado.

## Validação reproduzível

```bash
.venv/bin/python scripts/test_isolated.py
.venv/bin/python scripts/preview_branding.py --output /caminho/novo/preview
```

O segundo comando exige diretório ainda inexistente. Não carrega dotenv nem abre
câmeras/filas reais. Gera clipes sintéticos com áudio, antes/depois em MP4/JPEG,
marca oficial e exemplos explicitamente demonstrativos de arena/patrocinadores.
`validation.json` contém tempos de encode, metadados e hashes. Testes cobrem escopo,
geometria, pixels/alpha, resolução alternativa, ativos inválidos, modos leve/DEV,
congelamento e retries. Isso não substitui validação visual com as artes oficiais
de cada arena, clipe autorizado de câmera e benchmark no Raspberry Pi alvo.

### Evidência da primeira composição (borda externa, superada)

Prévia em `/home/oendel/Documentos/grava-nois-branding-preview-20261202`, com antes,
depois, JPEGs e `validation.json`. Fonte sintética de 3 s, 24 fps, áudio AAC;
Linux x86_64, Intel i5-13420H, FFmpeg 6.1.1, libx264 medium/CRF 18, uma thread.

| Fonte | Saída | Tempo de composição |
| --- | --- | --- |
| 960 × 540 | 960 × 620 | 1,164 s |
| 640 × 480 | 640 × 552 | 0,751 s |

Duração e 24 fps mantidos. Medição de parede inclui probe/encode, sem captura
concorrente; não mede CPU/RSS/temperatura nem representa Raspberry Pi. Verificação
visual confirmou os três locais e ausência de marca central. A arena e os
patrocinadores da demonstração são fictícios; a marca Grava Nóis é o PNG oficial.

Validação automatizada desta entrega: suíte completa com 525 testes aprovados e 1
ignorado (câmera opt-in); cobertura de branches de domain/application em 92,40%.
Ruff dos módulos/scripts/testes novos e `git diff --check` aprovados. No frontend,
build isolado e 6 testes de thumbnail passaram; Chrome headless confirmou
`object-fit: contain` com vídeo 960 × 620 no componente real. Sem API ou AWS reais.

### Rodapé sobreposto — referência aprovada

Novas prévias em `/home/oendel/Documentos/grava-nois-branding-overlay-20261202`,
com clipes sintéticos 1024 × 576 e 640 × 480, mantendo essas dimensões na saída.
A proporção da faixa é 80/576, sem padding por padrão e com fundo opaco; a arte
consolidada usa contain e preserva sua proporção, com fundo de ponta a ponta.
Os testes verificam os limites da faixa, pixels imediatamente acima dela, dimensões,
áudio/duração/fps e a compatibilidade de snapshots v1 com borda externa.

Medição da composição sobreposta: clipes de 3 s a 24 fps, libx264 medium/CRF 18,
uma thread, no mesmo ambiente Linux x86_64 acima: 1,155 s em 1024 × 576 e
0,773 s em 640 × 480. Duração, fps e dimensões preservados; não representa
benchmark em Raspberry Pi nem medição sob captura concorrente.

Validação da correção: 527 testes aprovados, 1 ignorado (câmera opt-in),
cobertura de branches de domain/application em 92,40%; Ruff e diff-check aprovados.

## Faixas geradas no backend — atualização dinâmica

`processing.watermark.branding` v1 contém clientId, revision, footerHeight, arena
opcional e cameras (cameraId → referência da faixa pronta ou null). O backend gera
cada PNG; o device não monta logos individuais. Até quatro patrocinadores por arena,
editáveis pelo próprio cliente e admin em endpoints específicos. Institucional protegida.

Capacidade `brandingVersion:1` anunciada no inventário. Enquanto MQTT estiver conectado,
uma thread separada atualiza inventário após 30 s e a cada cinco minutos, incluindo
resoluções observadas; não consulta a API em DEV. O callback MQTT/captura não espera
esse trabalho. Sem resolução conhecida, a aplicação aguarda; mudança de proporção
recebe variante nova. Até lá, contain preserva a faixa disponível sem esticá-la.

Downloads HMAC usam o catálogo existente por device. SHA/dimensões e escrita atômica
precedem ativação; falha mantém a configuração anterior. Cache local máximo de
128 PNGs/64 MiB, sem apagar revisões referenciadas. Configuração persiste em
`GN_SPONSOR_BANNER_JSON` gerenciado e no config.json, preservada por ambos os conversores.
Não preencher manualmente essa variável para simular confirmação remota.

Perfil remoto aplicado prevalece sobre o JSON local. Cliente divergente/ausente não
herda marcas. Arena reutiliza a referência clientTop existente; ausência é opcional.
Faixa já contém fundo/alpha, evitando aplicar opacidade/fundo duas vezes. PNGs mantêm
contain; quadro segue W×H, com alinhamento de no máximo 1 pixel para fonte ímpar.

Worker imediato e diferido congelam revisão/bytes; retries e arquivos anteriores
não são recompostos. Novos clipes sem patrocinadores não têm rodapé. Master desativado,
modo leve e DEV preservam suas regras. Thumbnail vem do arquivo final; AWS inalterada.

Prévia integrada offline, após gerar PNGs com `tools/preview-sponsor-banners.cjs` da API:
`.venv/bin/python scripts/preview_branding.py --output /diretorio/novo --banner-directory /diretorio/da/api`.
Evidência local em `/home/oendel/Documentos/grava-nois-patrocinadores-dinamicos-20261202/video`:
1024×576 e 640×480 permanecem com essas dimensões, 3 s/24 fps e áudio; composição
1,113 s e 0,735 s no i5-13420H, libx264 medium/CRF18/uma thread. Artes demonstrativas.
Não equivale à homologação de câmera/Raspberry Pi ou serviços externos.

## Editor compartilhado e composição conjunta (2026-12-02)

Menu administrativo **Editar Clipe Final**, rota `/admin/final-clip-editor`; Clientes,
Operações e ClientArena montam FinalClipEditor, com painéis de logos e sponsors.
Motor de movimento/resize/teclado e loader Blob compartilhados. Cliente mantém apenas
sponsors; geometria institucional é administrativa e seu arquivo permanece protegido.
Salvamentos de layout por device e sponsors por arena são separados e versionados.

`processing.watermark.compositionMode=layout_with_footer_v1` exige inventário autenticado
`finalClipEditorVersion:1` e layout v2 válido. API rejeita sobreposição com a faixa.
O novo snapshot branding v3 usa todas as caixas v2 e acrescenta faixa, sem duplicar
branding.arena. Vertical é calculado antes das camadas; entrada sem esse modo preserva
comportamento anterior. Snapshot diferido copia também bottom_watermark como quarto
asset; versões antigas não são reinterpretadas. Não fazer downgrade com filas novas.

Upload humano de logos: PNG estático até 2 MiB, 8192 por lado e 16 megapixels.
Subprocesso remove apenas bordas alpha=0, reduz sem ampliar até 2048 por lado e
rejeita saída acima de 2 MiB. Branco e semitransparência são preservados; contain
centraliza na caixa. Import HMAC, institucional, faixas prontas e assets antigos
não recebem trim. Não há geração no movimento do mouse nem nova migration.

Implantar API primeiro, system/conversores depois, frontend por último. A edição
completa fica bloqueada sem capacidade; só salvar layout ativa o modo novo. Se logos
legadas ocupam o rodapé, ajustar/desativar explicitamente antes de ativar a faixa.
Confirmar pelo report e novo clipe; HTTP aceito não confirma aplicação. DEV, modo leve,
metadata→S3→finalize e retenção de assets/filas continuam com seus contratos.
Piloto físico e benchmark no Raspberry Pi permanecem pendentes nesta entrega.

### Fundo das logos no editor compartilhado

Em `layout_with_footer_v1`, cada placement aceita `backgroundOpacity` opcional.
O renderer desenha preto ou branco (`backgroundColor`, ausente=black) na caixa
arredondada para dentro, antes do PNG com sua
própria opacidade; não reutiliza `options.backgroundOpacity` nem o alpha do rodapé.
Sem o campo, não há camada adicional. Snapshot v3 conserva o valor; o renderer de
layout v2 também respeita o campo em snapshots compatíveis. Sem alteração na
quantidade de encodes, resolução, metadata→S3→finalize ou modo leve. Contrato,
capacidade e limites: [Watermarks](WATERMARK_LAYOUT.md#fundo-preto-independente-por-logo).
