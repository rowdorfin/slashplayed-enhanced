# RT 2.3 — evidência dos logs (sessão 2342af8)

**Escopo:** extrair o que os logs existentes provam sobre render targets, sem
repetir o inventário teórico e sem tocar no runtime. Fonte primária, só leitura:

- `work-t009k/logs/2342af8-sp-metal-diag.log` — `SP_RT_HIST`, `SP_RT_TOP`,
  `SP_MEM`, `SP_BC_FALLBACK summary`.
- `work-t009k/logs/2342af8-spconsole.log` — configuração efetiva da sessão.

O pico usado abaixo é o resumo cujo `SP_MEM` está na linha 3029
(`deviceCurrentAllocatedSize=1.621.147.648` = 1546,0 MiB;
`metalTracked=1.601.081.996` = 1526,9 MiB), com `SP_RT_HIST` em 2943–3021 e
`SP_RT_TOP` em 3022. O último resumo (`SP_MEM` em 3114) aparece como
comparação.

## Configuração da sessão (importante para ler os números)

`2342af8-spconsole.log:53-69` mostra que a sessão rodou no preset A16 Low
Memory: `RenderScale=0.5`, `graphicsShadowQuality=0`,
`graphicsParticleDensity=1`, `graphicsSSAO=0`, `graphicsGroundClutter=0`,
`graphicsTextureResolution=0`, `graphicsViewDistance=0`,
`graphicsEnvironmentDetail=0`, `graphicsLiquidDetail=0`,
`graphicsPBRLiquidDetail=0`, `graphicsProjectedTextures=0`,
`graphicsDepthEffects=0`, `graphicsComputeEffects=0`,
`ffxAntiAliasingMode=0`, `MSAAQuality=0`, `textureFilteringMode=0`,
`useHighResTextures=0`, `useMaxFPS=1`, `maxFPS=30`.

Consequência: os 148,5 MiB de RT abaixo já são o **piso** desse conjunto de
CVars. Aumentar qualidade só pode adicionar memória; não há, neste log, uma
CVar de qualidade que esteja “ligada” e possa ser desligada para economizar.

## (a) Maiores render targets no pico

Campos do log: `size/fmt/storage/usage/allocated`. `storage=2` é Private em
todas as linhas. `usage`: 0x4 = RenderTarget; 0x5 = ShaderRead|RenderTarget;
0x7 = ShaderRead|ShaderWrite|RenderTarget; 0x15 =
ShaderRead|RenderTarget|PixelFormatView. O log **não grava sample count**;
a coluna “amostras” é inferência pela alocação, não um campo do log.

| # | Dimensão | fmt | Formato (inferido) | usage | vivos | criados | alocados | MiB | amostras |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 4096×4096 | 55 | R32Float | 0x7 | 1 | 1 | 67.108.864 | 64,00 | 1 (64 MiB exatos = 4 B/texel) |
| 2 | 640×445 | 115 | RGBA16Float | 0x5 | 8 | 8 | 18.481.152 | 17,62 | 1 (2,31 MB/textura ≈ 8 B/texel) |
| 3 | 1280×890 | 115 | RGBA16Float | 0x5 | 2 | 2 | 18.481.152 | 17,62 | 1 (9,24 MB/textura ≈ 8 B/texel) |
| 4 | 768×768 | 252 | Depth32Float | 0x15 | 1 | 1 | 9.568.256 | 9,12 | 4 (4,05× o tamanho de 1 amostra) |
| 5 | 1280×890 | 115 | RGBA16Float | 0x7 | 1 | 1 | 9.175.040 | 8,75 | 1 |
| 6 | 640×445 | 80 | BGRA8Unorm | 0x5 | 4 | 4 | 4.653.056 | 4,44 | 1 |
| 7 | 512×512 | 115 | RGBA16Float | 0x5 | 2 | 2 | 4.227.072 | 4,03 | 1 |
| 8 | 1024×32 | 115 | RGBA16Float | 0x5 | 14 | 46 | 3.899.392 | 3,72 | 1 |
| 9 | 640×445 | 55 | R32Float | 0x5 | 2 | 2 | 2.326.528 | 2,22 | n/d |
| 10 | 640×445 | 115 | RGBA16Float | 0x7 | 1 | 1 | 2.293.760 | 2,19 | 1 |
| 11 | 640×445 | 65 | RG32Float | 0x7 | 1 | 1 | 1.687.552 | 1,61 | n/d |
| 12 | 640×445 | 260 | Depth32Float_Stencil8 | 0x15 | 1 | 1 | 1.507.328 | 1,44 | n/d |
| 13 | 640×445 | 260 | Depth32Float_Stencil8 | 0x4 | 1 | 1 | 1.507.328 | 1,44 | n/d |
| 14 | 320×223 | 30 | R32Uint | 0x5 | 3 | 3 | 1.228.800 | 1,17 | n/d |
| 15 | 320×223 | 115 | RGBA16Float | 0x5 | 2 | 2 | 1.179.648 | 1,12 | 1 |

Somando todas as 45 linhas de `SP_RT_HIST` do pico (não só as 15 acima):

- **148,49 MiB** alocados, **80 texturas vivas**, 145 criações acumuladas nas
  classes (inclui classes já liberadas).
- Por formato: fmt 55 (R32Float) 67,50 MiB (45,5%); fmt 115 (RGBA16Float)
  57,61 MiB (38,8%); fmt 252 (Depth32Float) 9,13 MiB (6,1%); fmt 80
  (BGRA8Unorm) 5,43 MiB (3,7%); fmt 260 3,47 MiB (2,3%); o resto < 2%.
- Por usage: 0x7 = 77,58 MiB (52,2%); 0x5 = 58,32 MiB (39,3%);
  0x15 = 11,16 MiB (7,5%); 0x4 = 1,44 MiB (1,0%).
- No último resumo: 145,82 MiB, 69 vivas, com 145,82/1421,7 = 10,26% do
  `metalTracked`. A diferença para o pico é o `1024×32` e texturas
  transientes liberadas.

## (b) O RT 4096×4096 — o que dá e o que não dá para afirmar

Fatos (alta certeza, direto do log + aritmética):

1. É uma textura 4096×4096, formato **55**, storage Private, usage **0x7**
   (ShaderRead|ShaderWrite|RenderTarget), viva, 67.108.864 bytes = 64,00 MiB
   (`SP_RT_HIST` do pico; `SP_RT_TOP` em 3022).
2. 67.108.864 = 4096×4096×4, então 4 B/texel e **1 amostra**; não tem mip
   chain (mips dariam ~89,5 MB).
3. **Não é um formato de profundidade.** Profundidade no Metal são os formatos
   252 e 260; o log tem um `Depth32Float` 768×768 e `Depth32Float_Stencil8`
   640×445 como alvos de profundidade. O 4096² é R32Float, um formato de cor.
4. Ele **persiste com `graphicsShadowQuality=0`** (`spconsole:64`), então o log
   não sustenta atribuí-lo à CVar de sombra.

Inferência (baixa certeza): o usage 0x7 e o tamanho sugerem um alvo auxiliar
grande escrito por shader (heightfield, máscara de visibilidade, atlas de
dados ou sombra implementada como cor). **O log não tem label, passe nem
attachment**, e nenhuma CVar documentada em `spgraphics.h` aponta para ele.
Portanto:

- “é um shadow map” = **hipótese não confirmada**, grau de certeza baixo;
- “é depth + ShaderRead” = **incorreto**: não é depth e tem ShaderWrite;
- qualquer economia associada a ele = **teórica (C)**.

## (c) Parcela de render targets no total de Metal

No pico (mesmo resumo, mesma janela):

- RTs: **148,49 MiB**.
- `metalTracked`: **1526,9 MiB** → RT = **9,72%**.
- `deviceCurrentAllocatedSize`: **1546,0 MiB** → RT = **9,60%**.
- `phys_footprint`: 3895,0 MiB (inclui memória fora do Metal e compressão;
  não é a base da fração).

Ou seja, ~90% do Metal não são render targets: no mesmo resumo,
`textureLiveBytes` das texturas BC convertidas = 427,3 MiB (27,9%) e
`gameStandaloneBufferAllocatedBytes` = 521,9 MiB (34,2%). O RT de 64 MiB é
4,1% do Metal total e 43,1% dos RTs.

## (d) Economias legítimas por CVar vs. teóricas

Só CVars de `apps/client/spgraphics.h:150-166`. “Legítima” = a CVar existe e o
log mostra a alocação que ela escala; “teórica” = a CVar existe, mas o log não
liga a alocação a ela.

| CVar | Situação no log | Efeito medido/inferido | Classe |
| --- | --- | --- | --- |
| `RenderScale` (0,5 na sessão) | cadeia de RTs de tela = **63,62 MiB** (1280×890, 640×445, 320×223/222, 160×111, 80×55, 40×27, 20×13) | a 0,75 a cadeia iria a **143,15 MiB** (+79,53); a 0,85 a **183,87 MiB** (+120,24). Logo, Performance 0,5 vs Balanced 0,85 economiza ~**120 MiB de RT** | **A** na aritmética; **B** na premissa de que toda a cadeia escala |
| `graphicsShadowQuality` | já **0** | nenhuma economia: o 4096² R32Float (64 MiB) e o 768² depth (9,12 MiB) continuam existindo com 0. Subir a qualidade é que adicionaria custo | **C** para economia; **A** para “0 não removeu esses RTs” |
| `MSAAQuality` | já **0** | o único RT com cara de MSAA é o depth 768² a 4× (9,12 MiB); desligar MSAA poderia levá-lo a ~2,36 MiB (−6,8 MiB), mas o log não prova a ligação | **C** |
| `graphicsTextureResolution` / `useHighResTextures` | já **0/0** | não afetam RT; as texturas BC vivas somam 403,2 MiB no último resumo (384,6 MiB no anterior). Preservar resolução de textura mantém esse custo | **A** para “não é RT”; **C** para um número de economia |
| `graphicsViewDistance`, `graphicsEnvironmentDetail`, `graphicsGroundClutter`, `graphicsParticleDensity`, `graphicsSSAO`, `graphicsLiquidDetail`, `graphicsPBRLiquidDetail`, `graphicsProjectedTextures`, `graphicsDepthEffects`, `graphicsComputeEffects`, `textureFilteringMode`, `ffxAntiAliasingMode` | todos já no mínimo na sessão | não há bin de RT que apareça/desapareça com eles; o conjunto de 45 bins é estável. Economia de memória não demonstrada; o ganho esperado é GPU/FPS/calor | **C** para memória; **A** para “sem mudança de RT observada” |
| `maxFPS` (30) / `useMaxFPS` | já 30/1 | não aloca memória; afeta calor, bateria e p95 | **A** para “sem memória” |

Resumo das economias defensáveis:

- **RenderScale é a única alavanca de memória de RT comprovada por
  aritmética**: ~63,6 MiB a 0,5; ~143,2 MiB a 0,75; ~183,9 MiB a 0,85.
- **Nenhuma CVar documentada reduz o RT 4096² de 64 MiB**; o log mostra que ele
  sobrevive a `ShadowQuality=0`.
- **Sombra/MSAA** podem valer ~9,1 MiB (768² depth), não 64 MiB, e a ligação
  com a CVar não está provada.
- **Texturas** (403,2 MiB) são o maior bloco isolado, mas `TextureResolution`
  não é um alvo de RT e baixá-lo contraria a meta de preservar textura.
- Reduzir dimensão ou trocar formato dentro do shim **não** foi considerado,
  por decisão da tarefa.

## Classificação

| Item | Classe |
| --- | --- |
| Extração da tabela e dos totais de `SP_RT_HIST`/`SP_MEM` | **A** — reproduzível dos logs, sem código novo |
| 4096²: formato, usage, 64 MiB, 1 amostra, não-depth | **A** |
| 4096²: papel (shadow map ou outro) | **C** — log não tem label/passe |
| Parcela de RT no Metal (9,7%) | **A** |
| Economia por RenderScale (0,5 → 0,75/0,85) | **A** na conta, **B** na premissa de escala |
| Economia por ShadowQuality/MSAA | **C** — ligação não provada |
| Economia por CVars de efeitos secundários | **C** para memória; **A** para “sem RT observável” |
| Texturas 403,2 MiB não são RT | **A** |

## O que falta verificar

- Um log com `graphicsShadowQuality` diferente de 0 para ver se o 768² depth
  ou outro RT muda; sem isso, a economia de sombra continua teórica.
- Um log com `MSAAQuality` diferente para confirmar o 4× do depth 768².
- Um log em RenderScale 0,75/0,85 para validar a escala de toda a cadeia, ou
  um `SP_RT_HIST` com label de passe (não existe hoje).
- O papel do 4096² R32Float só se resolve com label/passe ou correlação de
  conteúdo, que o log não oferece.
