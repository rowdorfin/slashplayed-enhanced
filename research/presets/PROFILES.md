# A16 — perfis experimentais refinados (Performance, Balanced, Quality)

**Escopo:** marco 2.4 do OFFLINE-02 A2. Documento de proposta; nada aqui está
implementado, nenhum preset atual muda e nenhum padrão muda. As três colunas
são perfis **opt-in** independentes do backend (BC nativo ou fallback).

## Regras usadas

1. Só CVars que existem em `apps/client/spgraphics.h:151-170`.
2. Só valores já presentes numa coluna verificada da tabela ou nas asserções
   de `apps/client/tests/graphics.c:256-261`; nada inventado.
3. **Preservar resolução de textura e distância de visão**: as três colunas
   deixam `graphicsTextureResolution`, `useHighResTextures`,
   `graphicsViewDistance` e `graphicsEnvironmentDetail` em “manter”.
   O refinamento mexe só em efeitos secundários e no teto de FPS.
4. “manter” = o preset não escreve a CVar; o cliente continua com o valor
   atual. Não é um valor novo.
5. A memória citada vem do log real da sessão 2342af8
   (`research/render-targets/EVIDENCE.md`): RT total 148,49 MiB no pico,
   cadeia de tela 63,62 MiB a `RenderScale=0,5`, texturas BC 403,2 MiB no
   último resumo.

## Tabela dos três perfis

`P` = Performance, `B` = Balanced, `Q` = Quality. A coluna de custo compara o
perfil com o anterior quando há diferença; onde não há diferença, diz o que
**não** foi alterado.

| CVar (linha) | P | B | Q | Justificativa de custo por diferença |
| --- | --- | --- | --- | --- |
| `RenderScale` (151) | 0,5 | 0,85 | manter | Única alavanca de memória de RT comprovada: a cadeia de tela medida é 63,62 MiB a 0,5 e seria ~143,15 MiB a 0,75 e ~183,87 MiB a 0,85. B−P ≈ **+120,24 MiB de RT** se toda a cadeia escalar (premissa B). Q não escreve: mantém a escala do cliente. |
| `graphicsShadowQuality` (152) | 0 | 2 | manter | B acrescenta passes de sombra e, no máximo, o depth 768² de 9,12 MiB; esse depth existe até com 0, então o delta de alocação não está provado. O RT 4096² de 64 MiB não é atribuível a esta CVar. |
| `graphicsParticleDensity` (153) | 1 | 2 | manter | Custo de GPU/partículas; nenhum bin de RT do log muda com esta CVar. P reduz; B usa o valor verificado da coluna Balanceado; Q mantém. |
| `graphicsSSAO` (154) | 0 | 1 | manter | Passes de AO; não há RT identificável no log para SSAO. P remove; B usa 1 (coluna Balanceado); Q mantém. |
| `graphicsGroundClutter` (155) | 0 | 4 | manter | Draw calls/vegetação; sem efeito de RT observado. P remove; B usa 4 (coluna Balanceado); Q mantém. |
| `graphicsLiquidDetail` (159) | 0 | manter | manter | Só o valor 0 está verificado (coluna A16/Low); não há valor “médio” verificado. P desliga; B/Q mantêm. |
| `graphicsPBRLiquidDetail` (162) | 0 | manter | manter | Mesmo caso: só 0 verificado. |
| `graphicsProjectedTextures` (163) | 0 | manter | manter | Projeções (pegadas, marcas) custam passes; sem RT próprio no log. P desliga. |
| `graphicsDepthEffects` (160) | 0 | manter | manter | Só 0 verificado; custo de passe, não de RT medido. |
| `graphicsComputeEffects` (161) | 0 | manter | manter | Só 0 verificado; custo de compute, não de RT medido. |
| `textureFilteringMode` (166) | 0 | manter | manter | Só 0 verificado; afeta amostragem de textura, não aloca RT. |
| `ffxAntiAliasingMode` (167) | 0 | manter | manter | Só 0 verificado; AA custa fill rate. |
| `MSAAQuality` (168) | 0 | manter | manter | O log tem um depth 768² com cara de 4× (9,12 MiB); desligar MSAA poderia economizar ~6,8 MiB, mas a ligação não está provada (C). P usa 0; B/Q mantêm. |
| `graphicsTextureResolution` (156) | manter | manter | manter | **Preservada**: a coluna Balanceado original tem 1 e a Low tem 0, mas o objetivo é não trocar resolução de textura. As texturas BC somam 403,2 MiB; mexer aqui seria a maior economia, e é justamente o que estes perfis não fazem. |
| `useHighResTextures` (170) | manter | manter | manter | **Preservada**; só o valor 0 existe na coluna Low Memory, e baixar contraria o objetivo. |
| `graphicsViewDistance` (164) | manter | manter | manter | **Preservada**; só 0 verificado (Low), e reduzir distância não é “efeito secundário”. |
| `graphicsEnvironmentDetail` (165) | manter | manter | manter | Preservado junto da distância; reduzir ambiente muda a cena, não só o custo. |
| `useMaxFPS` (157) | 1 | 1 | 1 | Sem custo de memória; é o interruptor do teto. |
| `maxFPS` (158) | 30 | 45 | 60 | P 30, B 45, Q 60: custo é calor/bateria/p95, não alocação. São os três valores verificados na tabela. |
| `RAIDsettingsEnabled` (169) | manter | manter | manter | Não é efeito gráfico; não se mexe. |

## O que muda em relação às propostas do OFFLINE-01

- **Performance** deixa de ser idêntico ao A16 Low Memory: mantém resolução de
  textura e distância de visão, e reduz só os efeitos secundários. O ganho de
  memória de RT continua vindo do `RenderScale=0,5`; o custo de textura
  (403,2 MiB medidos) é preservado de propósito.
- **Balanced** mantém os valores verificados da coluna Balanceado para sombra,
  partículas, SSAO e clutter, mas **não** escreve `graphicsTextureResolution=1`
  nem distância: preserva o que o cliente já tem. O custo vs. P é
  predominantemente `RenderScale` (até ~120 MiB de RT) mais passes de GPU.
- **Quality** continua conservador: não escreve resolução, textura, distância
  nem efeitos; só fixa `useMaxFPS=1` e `maxFPS=60`. É o perfil que não introduz
  regressão de conteúdo.

## O que estes perfis não fazem

- Não reduzem dimensão nem trocam formato de RT dentro do shim.
- Não baixam resolução de textura, `useHighResTextures` ou distância de visão.
- Não usam CVars de streaming/cache nem tentam controlar o RT 4096² R32Float:
  nenhuma CVar documentada aponta para ele (2.3).
- Não mudam preset atual, padrão do perfil A16, backend ou código.

## Como validar antes de qualquer implementação

1. Rodar cada perfil por uma sessão no iPad e comparar, no mesmo ponto:
   `SP_MEM`, `SP_RT_TOP`, `SP_BC_FALLBACK summary` e FPS/p95.
2. Confirmar a premissa do `RenderScale`: a cadeia de tela deve escalar com o
   quadrado da escala; se algum RT não escalar, corrigir a conta.
3. Para sombra/MSAA, comparar com `graphicsShadowQuality`/`MSAAQuality`
   diferentes de 0; sem isso, a economia de ~6,8–9,1 MiB continua teórica.
4. Critério de aceite: nenhuma regressão de resolução de textura ou distância;
   memória de RT dentro do previsto; FPS/p95 e calor medidos, não estimados.

## Classificação

| Item | Classe |
| --- | --- |
| Tabela de CVars e valores verificados | **A** — todas as linhas vêm de `spgraphics.h:151-170` |
| Aritmética de RenderScale a partir do log | **A/B** — conta A, premissa de escala B |
| Economia de sombra/MSAA | **C** — ligação não provada |
| Perfis como proposta | **C** — documento, sem implementação |
| Nada alterado no runtime/padrões | **A** — verificado por escopo (só este arquivo) |
