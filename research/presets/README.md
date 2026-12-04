# A16 graphics presets — proposals only

Marco 2.5 do OFFLINE-01 A2. Nada aqui foi implementado: são propostas em
documento, sem alterar padrões estáveis e sem tocar em `apps/client`. Os nomes
de CVars e os valores abaixo foram conferidos no código do repositório; valores
que não existem numa coluna verificada ficam como "manter" em vez de inventar.

## Fonte e regra de verificação

- `apps/client/spgraphics.h:145-166` — a tabela `sp_graphics_cvars` com as
  colunas dos presets atuais: Performance (`0,75`), Balanceado (`0,85`),
  Qualidade (deixa como está), A16 (`0,5`) e A16 Low Memory (`0,5`).
- `apps/client/tests/graphics.c:256-261` — asserções do preset Low Memory:
  `RenderScale 0.5`, `graphicsShadowQuality 0`, `graphicsParticleDensity 1`,
  `graphicsSSAO 0`, `graphicsGroundClutter 0`, `graphicsTextureResolution 0`,
  `graphicsViewDistance 0`, `graphicsEnvironmentDetail 0`,
  `graphicsLiquidDetail 0`, `graphicsProjectedTextures 0`, `MSAAQuality 0`,
  `ffxAntiAliasingMode 0`.
- `docs/T009-I-REPORT.md:31` (workspace) — o Low Memory já grava todas as
  CVars legítimas de memória do 1.60.1; não há CVar de streaming/cache nem do
  RT 4096².

Regra: só entram valores que já aparecem numa coluna existente da tabela ou
nas asserções acima. Se um valor não foi verificado, a célula diz "manter".
Isso evita repetir o erro da T008, que pedia textura Alta num preset de
desempenho.

## Proposta: A16 Desempenho

Equivale ao Low Memory atual, com teto de 30 FPS explícito. Todos os valores
já são gravados pelo Low Memory.

| CVar | Valor | Origem |
| --- | --- | --- |
| `RenderScale` | 0,5 | `spgraphics.h:146` |
| `graphicsShadowQuality` | 0 | `spgraphics.h:147` |
| `graphicsParticleDensity` | 1 | `spgraphics.h:148` |
| `graphicsSSAO` | 0 | `spgraphics.h:149` |
| `graphicsGroundClutter` | 0 | `spgraphics.h:150` |
| `graphicsTextureResolution` | 0 | `spgraphics.h:151` |
| `useMaxFPS` | 1 | `spgraphics.h:152` |
| `maxFPS` | 30 | `spgraphics.h:153` |
| `graphicsLiquidDetail` | 0 | `spgraphics.h:154` |
| `graphicsDepthEffects` | 0 | `spgraphics.h:155` |
| `graphicsComputeEffects` | 0 | `spgraphics.h:156` |
| `graphicsPBRLiquidDetail` | 0 | `spgraphics.h:157` |
| `graphicsProjectedTextures` | 0 | `spgraphics.h:158` |
| `graphicsViewDistance` | 0 | `spgraphics.h:159` |
| `graphicsEnvironmentDetail` | 0 | `spgraphics.h:160` |
| `textureFilteringMode` | 0 | `spgraphics.h:161` |
| `ffxAntiAliasingMode` | 0 | `spgraphics.h:162` |
| `MSAAQuality` | 0 | `spgraphics.h:163` |
| `RAIDsettingsEnabled` | 0 | `spgraphics.h:164` |
| `useHighResTextures` | 0 | `spgraphics.h:165` |

Memória teórica: com 0,5 de escala, cada alvo do tamanho da tela cai para 25%
(2560×1238 BGRA8: 12,09 → 3,02 MiB). Se o RT 4096² for shadow map,
`graphicsShadowQuality=0` pode evitar 64 MiB (ou 256 MiB em quatro cascatas);
o papel do RT não está confirmado.

## Proposta: A16 Balanceado

Usa só valores que já existem na coluna Balanceado ou no Low Memory. As CVars
sem valor verificado para este preset ficam "manter" — não são chutadas.

| CVar | Valor | Origem |
| --- | --- | --- |
| `RenderScale` | 0,85 | coluna Balanceado, `spgraphics.h:146` (0,75 é a coluna Performance) |
| `graphicsShadowQuality` | 2 | coluna Balanceado, `spgraphics.h:147` |
| `graphicsParticleDensity` | 2 | coluna Balanceado, `spgraphics.h:148` |
| `graphicsSSAO` | 1 | coluna Balanceado, `spgraphics.h:149` |
| `graphicsGroundClutter` | 4 | coluna Balanceado, `spgraphics.h:150` |
| `graphicsTextureResolution` | 1 | coluna Balanceado, `spgraphics.h:151` |
| `useMaxFPS` | 1 | `spgraphics.h:152` |
| `maxFPS` | 45 | coluna Balanceado, `spgraphics.h:153` |
| `graphicsLiquidDetail` | manter | sem valor verificado |
| `graphicsDepthEffects` | manter | sem valor verificado |
| `graphicsComputeEffects` | manter | sem valor verificado |
| `graphicsPBRLiquidDetail` | manter | sem valor verificado |
| `graphicsProjectedTextures` | manter | sem valor verificado |
| `graphicsViewDistance` | manter | sem valor verificado |
| `graphicsEnvironmentDetail` | manter | sem valor verificado |
| `textureFilteringMode` | manter | sem valor verificado |
| `ffxAntiAliasingMode` | manter | sem valor verificado |
| `MSAAQuality` | manter | sem valor verificado |
| `RAIDsettingsEnabled` | manter | sem valor verificado |
| `useHighResTextures` | manter | sem valor verificado |

O `RenderScale` do Balanceado é **0,85**, da própria coluna Balanceado em
`spgraphics.h:146` (é o valor que o estado atual do arquivo já usa). O 0,75 é
da coluna **Performance**, não do Balanceado; usá-lo misturaria dois presets.
As demais CVars vêm da coluna Balanceado, como a tabela indica.

Memória teórica: 0,85 reduz cada alvo de tela para 72,25% (12,09 → 8,74 MiB);
textura em 1 (em vez de 0) aumenta a memória de textura, então o saldo só o
aparelho mostra. Não prometer ganho líquido.

## Proposta: A16 Qualidade

Conservadora: não mexe em resolução nem em textura; só Fixa o teto de FPS e
mantém o resto como o jogo escolheu. É o oposto de "qualidade máxima" — é o
preset que não introduz regressão.

| CVar | Valor | Origem |
| --- | --- | --- |
| `RenderScale` | manter | coluna Qualidade é NULL |
| `useMaxFPS` | 1 | `spgraphics.h:152` |
| `maxFPS` | 60 | coluna Qualidade, `spgraphics.h:153` |
| todas as outras | manter | sem valor verificado para Qualidade |

Se o objetivo for uma qualidade visual maior, os candidatos naturais são
`graphicsShadowQuality`, `graphicsParticleDensity`, `graphicsSSAO`,
`graphicsGroundClutter` e `graphicsTextureResolution`, mas os valores altos
(3/4/2) não estão verificados nas colunas atuais. Precisam de uma conferência
na `Graphics.lua` 1.60.1 antes de virar preset; não entram nesta proposta.

## Critério de aprovação dos presets

1. Só CVars existentes na tabela `sp_graphics_cvars`.
2. Só valores já gravados por um preset atual ou por uma asserção do teste.
3. Nada de padrão novo: os presets continuam opt-in; o padrão do perfil A16
   não muda.
4. O preset é independente do backend (BC nativo ou fallback), conforme as
   diretrizes permanentes.
5. Medir no iPad: FPS/p95, `SP_MEM`/footprint, `SP_RT_TOP` e
   `SP_BC_HIST bc=132..135`. Sem esses números, a economia é teórica.

## O que não foi proposto

- CVars de streaming/cache ou do RT 4096²: não existem nas fontes 1.60.1.
- Valores altos de sombra/partícula/SSAO/textura sem verificação.
- Qualquer mudança de formato de RT ou de storage (marco 2.3).
- MetalFX no drawable final (marco 2.4).
