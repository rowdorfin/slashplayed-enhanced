# OFFLINE-02 A2 — elegibilidade BC2/BC3 e diagnóstico

**Estado:** marcos 2.1 e 2.2 concluídos offline; nada habilitado no runtime.
Worktree `~/slashplayed-a16/app-off02-gfx`, branch `offline-02-gfx`, base
`7f1d3d4` (integração do offline-01).

## Commits

| Commit | Marco | O quê |
| --- | --- | --- |
| `fb64ce7` | 2.1 | conclusão: não há sinal seguro de alfa na criação |
| este commit | 2.2 | biblioteca de diagnóstico + testes + benchmark |

## Marco 2.1 — não existe elegibilidade segura na criação

Pergunta: no momento em que o shim cria a textura física, algum dado prova que
ela será opaca em todos os mips, slices, elementos de array e atualizações
futuras? **Não.**

- A decisão de formato acontece em `newTexture`
  (`shims/metal/spbcfallback.m:1205-1238`): `SPBC1CompactEligible`
  (`spbcastc.c:6-12`) recebe só formato, tipo, usage, storage e o flag de
  fábrica standalone. Não existe parâmetro de alfa nem de conteúdo.
- `converted` fixa `physicalFormat`/`compact` (`spbcfallback.m:1064-1074`), o
  metadado é imutável após publicação (`1118-1120`) e a textura é publicada ao
  guest em `1121` — antes de qualquer upload.
- O conteúdo chega depois por `uploadBC` (`844-904`), por `replaceRegion`
  parcial (`906-925`) e por blits buffer→textura (`1527-1620`). Uma textura
  opaca no primeiro upload pode receber alfa depois; o formato não pode mudar.
- Heap nunca escolhe ASTC (`1241-1259`) porque o sizing precisa concordar com
  `heapTextureSizeAndAlignWithDescriptor` (`1184-1193`).

Classificação das fontes (detalhe e citações em
`research/eligibility/README.md`):

| Fonte | Classe |
| --- | --- |
| Formato BC2/BC3 vs BC1 | INSEGURA — armazenar alfa não prova uso de alfa |
| `usage`, sRGB, dimensões, mips | INSEGURA — sem sinal de opacidade |
| Nome/label | INSEGURA — opcional, escolhido pelo cliente |
| Primeiro `replaceRegion` | INSEGURA — prova só o conteúdo inicial; textura já publicada |
| Heap | INSEGURA/bloqueada — ASTC não é escolhido e o sizing precede a alocação |
| Criação adiada até upload completo | INSEGURA — guest usa a textura imediatamente; `pixelFormat` é imutável |
| Metadado do cliente | DESCONHECIDO — não existe API Metal; só com cooperação do cliente |

**Resultado: classe C (pesquisa).** Nenhum gancho de runtime deve demover
BC2/BC3 com base em descriptor, usage, label, heap ou primeiro upload.

## Marco 2.2 — biblioteca de diagnóstico

Arquivos novos, C puro, sem Metal:

- `shims/metal/spbceligibility.h` — API.
- `shims/metal/spbceligibility.c` — classificação e contadores.
- `shims/metal/tests/test_bc_eligibility.c` — testes de host com ASan/UBSan.
- `shims/metal/tests/bench_bc_eligibility.c` — custo por bloco.
- `shims/metal/tests/run.sh` — passa a compilar e rodar os dois.

A biblioteca é **desligada por padrão** (`SPBCEligibilityInit` deixa
`enabled = false`). Quando ligada, conta:

- texturas BC2/BC3, sRGB, por bucket de dimensão e de mips;
- blocos vistos/amostrados/parciais;
- blocos com alfa opaco, binário (0/255) e graduado, por formato;
- chamadas de conteúdo e atualizações posteriores à primeira, e quantas
  texturas foram atualizadas;
- teto de economia RGBA8 → ASTC 4×4 para texturas cujos blocos amostrados são
  todos opacos: `savedUpperBytes` (só texturas de uma chamada, conservador) e
  `savedOptimisticBytes` (mantém texturas atualizadas que continuaram opacas).

Não guarda conteúdo, não aloca por bloco e usa contadores atômicos simples. A
amostragem é configurável (`SPBCEligibilityEnable(stats, N)`, 1 bloco a cada N)
e determinística por coordenada absoluta de bloco, nível e slice. Blocos
parcialmente cobertos nunca são classificados.

Linha de log (uma por resumo de 5 s, no gancho):

```text
SP_BC_ELIG enabled=1 sample=16 calls=... updates=... updatedTextures=...
textures=... bc2=... bc3=... srgb=... blocks=.../... partial=...
opaque=... binary=... graded=... bc2Alpha=.../.../... bc3Alpha=.../.../...
dims=... mips=... savedUpperBytes=... savedOptimisticBytes=...
```

### Gancho necessário em `spbcfallback.m`

Descrito linha a linha em `research/eligibility/README.md` (seção “Gancho
exato”). Resumo:

1. `#include "spbceligibility.h"` e `static SPBCEligibility spBCEligibility;`.
2. Campo `SPBCEligibilityTexture eligibility` em `SPBCTextureInfo`.
3. `SPBCEligibilityInit` + env `SP_BC_ELIG=1` (e `SP_BC_ELIG_SAMPLE=N`) em
   `spBCInstall`.
4. `SPBCEligibilityBegin` em `converted`, só na textura raiz.
5. `SPBCEligibilityBlocks` em `uploadBC`, depois de `SPBCMakeLayout` vencer.
6. `SPBCEligibilityLog` em `spBCSummary`, junto de `SP_BC_COMPACT`.
7. `../metal/spbceligibility.c` na linha de link de
   `shims/generated/build.sh:29`.

Cobertura: mede `replaceRegion`/`uploadBC`. Blits buffer→textura não passam por
`uploadBC`; sem um segundo gancho em `stageUpload`, a linha é um limite inferior
do tráfego e um teto da fração opaca.

## Testes e custo

Comando: `bash shims/metal/tests/run.sh` — todos os testes anteriores e o novo
passam (`SP_BC_ELIG tests passed`), com cc 15.2.0 em x86_64, ASan/UBSan.

Cobertura do teste: opaco/binário/graduado em BC2 e BC3, textura mista,
atualização removendo o crédito estrito, região parcial/desalinhada, amostragem
1-em-N, stride de linha, buckets de dimensão/mips, sRGB, formato não suportado,
e desligado sem mover contador.

Benchmark de host (`-O1`, 4096 blocos/chamada, 200 chamadas):

```text
SP_BC_ELIG bench blocks=4096 iterations=200 bc2Every1NsPerBlock=20.30 \
  bc2Every8NsPerBlock=6.86 bc3Every1NsPerBlock=30.76 disabledNsPerCall=4.91
```

A 20–31 ns por bloco, uma textura 1024² (65.536 blocos) custa ~1,3–2,0 ms para
varrer inteira; com `sample=16`, ~1/16. Desligada, ~5 ns por chamada e nenhum
contador se move. O custo é dominado pelos incrementos atômicos, não pela
classificação.

## Limitações e próximos passos

- Nada foi integrado no runtime; o BC1 compacto e o caminho RGBA8 continuam
  intactos. O gancho é do líder.
- A amostragem pode perder uma região pequena de alfa; os bytes salvos são
  teto, não medição. O log carrega `sample=N` para deixar isso explícito.
- `savedUpperBytes` só considera texturas de uma chamada; texturas com mips
  enviados em chamadas separadas entram apenas no otimista. A escolha é
  conservadora porque uma prova de criação não sobrevive a uma atualização.
- Blits e `generateMipmapsForTexture:` não são contados (o último é recusado em
  textura compacta de qualquer forma).
- Próximo passo possível: rodar `SP_BC_ELIG=1` no iPad com `sample=16` por uma
  sessão e comparar `SP_BC_ELIG` com `SP_BC_HIST`; só depois discutir qualquer
  experimento opt-in.
