# Elegibilidade BC2/BC3 — o que o shim sabe na criação da textura

Marco 2.1 do OFFLINE-02 A2. Pergunta: **no momento em que a textura física é
criada, o shim recebe algum dado que permita saber se ela terá alfa?**

Resposta curta: **não.** Nenhuma das fontes disponíveis prova que a textura
inteira (todos os mips, slices, elementos de array e atualizações futuras) é
opaca. A decisão de formato acontece antes de qualquer conteúdo, e a textura já
foi entregue ao cliente quando o primeiro conteúdo chega.

## Onde a decisão acontece

- `shims/metal/spbcfallback.m:1205-1238` — `newTexture` recebe apenas o
  `MTLTextureDescriptor` e chama a fábrica real. O formato físico alternativo
  (ASTC) é escolhido em `1230-1233` com
  `SPBC1CompactEligible(descriptor.pixelFormat, descriptor.textureType,
  descriptor.usage, descriptor.storageMode, standalone, true)`.
- `shims/metal/spbcastc.c:6` — `SPBC1CompactEligible` só aceita BC1
  (formatos 130/131); não existe parâmetro de alfa nem de conteúdo.
- `shims/metal/spbcfallback.m:1064-1094` — `converted` grava o formato físico
  observado (`texture.pixelFormat`) e o tamanho; `1068-1071` fixa
  `physicalFormat`/`compact`. O comentário em `1118-1120` declara o metadado
  imutável depois de publicado (`OBJC_ASSOCIATION_RETAIN_NONATOMIC`).
- `shims/metal/spbcfallback.m:1121` — `object_setClass` publica a textura
  convertida ao cliente. A partir daí o guest tem um `id<MTLTexture>` válido.
- `shims/metal/spbcfallback.m:844-904` — `uploadBC` converte bloco a bloco no
  `replaceRegion` e nunca decide formato; `712-732` só conta punch-through para
  telemetria. `906-925` aceita qualquer região/parcial.
- `shims/metal/spbcfallback.m:1527-1620` — blits buffer→textura também entregam
  conteúdo depois da criação (decodificados no commit, `1488-1520`).
- `shims/metal/spbcfallback.m:1770-1781` — `generateMipmapsForTexture:` é
  recusado em textura compacta, ou seja, o caminho ASTC nem reproduz a geração
  de mips do caminho RGBA8.

## Fontes possíveis, uma a uma

| Fonte | Classificação | Por quê |
| --- | --- | --- |
| Formato BC2/BC3 vs BC1 | **INSEGURA** | BC2/BC3 sempre **armazenam** alfa; isso não diz se o conteúdo usa alfa. Uma textura BC3 100% opaca e uma com alfa graduado têm o mesmo descriptor. `spbcdecode.c:500-507` decodifica o alfa, mas só no upload. |
| `usage` (ShaderRead, RenderTarget, PixelFormatView) | **INSEGURA** | Não existe bit de "lê alfa". `spbcfallback.m:32-34` fixa os valores aceitos; nada distingue uma textura que amostra `.a` de uma opaca. |
| Nome/label da textura | **INSEGURA** | O label é escolhido pelo cliente, opcional, não enumerável no descriptor e não verificável. Nenhum invariante garante "sem alfa" por nome; um label ausente ou genérico não prova nada. |
| Primeiro `replaceRegion` (bytes iniciais) | **INSEGURA** | Prova, no máximo, que o **primeiro** conteúdo é opaco. A textura já foi publicada (`1121`) com formato fixo; uploads parciais (`906-925`), blits (`1527+`), mips não enviados no primeiro upload e atualizações posteriores podem introduzir alfa. Não há como trocar o formato depois. |
| Alocação em heap (`newTextureAtOffset`) | **INSEGURA / BLOQUEADA** | `1241-1259` nunca escolhe ASTC: o tamanho/alinhamento do heap precisa concordar com `heapTextureSizeAndAlignWithDescriptor` (`1184-1193`, comentário `1227-1228`). Uma escolha adiada quebraria essa consulta antes da alocação. |
| Dimensões, mips, array, tipo, sample count | **INSEGURA** | São geometria; não carregam sinal de alfa. |
| Variante sRGB | **INSEGURA** | Descreve espaço de cor, não opacidade. |
| `supportsBCTextureCompression` | **INSEGURA (irrelevante)** | É `NO` no A16; não diz nada sobre o conteúdo. |
| Arquitetura alternativa: adiar a criação até o primeiro upload completo | **INSEGURA** | O guest recebe a textura em `1121` e pode usá-la (views, encoders, readback) antes do primeiro upload. Metal não permite trocar o `pixelFormat` de uma textura existente; não há API para substituir o objeto por trás do ponteiro do cliente. |
| Metadado do cliente (manifesto, hint de aplicação) | **DESCONHECIDA / INEXISTENTE** | Não há API Metal para "esta textura usará alfa". O cliente é binário fechado; qualquer convenção nossa (label, formato) seria heurística, não invariante. Só valeria com cooperação explícita do cliente, que não existe hoje. |

## Conclusão do marco 2.1

Não existe mecanismo **seguro** para saber a elegibilidade antes da criação
física. O máximo que se pode provar com os dados disponíveis é uma propriedade
**temporal** ("o conteúdo visto até agora é opaco"), e ela não autoriza trocar
um formato já entregue nem sobrevive a atualizações posteriores. Portanto:

- nenhum gancho de runtime deve demover BC2/BC3 para BC1/ASTC com base em
  descriptor, usage, label, heap ou primeiro upload;
- o trabalho permitido é um protótipo isolado (classificação de alfa e prova de
  conteúdo) mais instrumentação opt-in;
- a instrumentação mede a fração opaca **observada** e o teto de economia, sem
  prometer ganho físico.

## Marco 2.2 — biblioteca de diagnóstico

Arquivos novos (nenhum toca `spbcfallback.m`):

- `shims/metal/spbceligibility.h` — API C pura, sem Metal.
- `shims/metal/spbceligibility.c` — classificação de alfa e contadores.
- `shims/metal/tests/test_bc_eligibility.c` — testes de host (ASan/UBSan).
- `shims/metal/tests/bench_bc_eligibility.c` — custo por bloco.
- `shims/metal/tests/run.sh` — compila e roda os dois acima.

### API

- `SPBC2BlockAlpha` / `SPBC3BlockAlpha` classificam a metade de alfa de um
  bloco: `opaque` (tudo 255), `binary` (só 0/255, com algum 0) ou `graded`.
  BC3 usa as mesmas tabelas de `spbcdecode.c:130-145`.
- `SPBCEligibilityInit` deixa `enabled = false` e `sampleEvery = 1`.
  `SPBCEligibilityEnable(stats, N)` liga e amostra 1 bloco a cada N.
- `SPBCEligibilityBegin` registra a textura raiz no momento da criação: conta
  formato (BC2/BC3), sRGB, dimensão, mips, e calcula uma vez os bytes RGBA8
  (baseline do aparelho) e ASTC 4×4 (destino) com `SPBCTextureBytes` /
  `SPBCASTCTextureBytes` de `spbclayout.c`.
- `SPBCEligibilityBlocks` recebe uma região de upload (blocos BC2/BC3, stride,
  origem em texels, largura, altura, nível, slice) e atualiza contadores.
  Blocos parcialmente cobertos nunca são classificados: os texels de fora vêm
  de conteúdo anterior e não provam nada. A amostragem é um passo determinístico
  sobre coordenadas absolutas de bloco, nível e slice, então não depende da
  ordem dos uploads.
- `SPBCEligibilityLog` devolve uma linha `SP_BC_ELIG ...` (snprintf).

Limites explícitos da conta: a textura só entra em `savedUpperBytes` se uma
única chamada de conteúdo cobriu blocos amostrados todos opacos e nenhum bloco
parcial; `savedOptimisticBytes` mantém a textura mesmo com chamadas posteriores,
desde que o alfa amostrado continue opaco. Por serem amostrados, ambos são
**tetos**, não medições; a linha carrega `sample=N`.

### Gancho exato para o líder (sem editar `spbcfallback.m`)

1. Incluir `"spbceligibility.h"` perto de `spbcfallback.m:22`.
2. Perto de `spbcfallback.m:107` (`static SPBCStaging spBCStaging;`), declarar
   `static SPBCEligibility spBCEligibility;`.
3. Em `SPBCTextureInfo` (`spbcfallback.m:169-179`), adicionar
   `@public SPBCEligibilityTexture eligibility;` (o tipo é C puro; `memset`
   implícito do objeto não é garantido, então `SPBCEligibilityBegin` zera).
4. Em `spBCInstall` (`spbcfallback.m:1993`), depois do `if (!enabled) return;`
   em `spbcfallback.m:2011`:
   ```c
   SPBCEligibilityInit(&spBCEligibility);
   const char *elig = getenv("SP_BC_ELIG");
   if (elig && strcmp(elig, "1") == 0) {
       const char *sample = getenv("SP_BC_ELIG_SAMPLE");
       SPBCEligibilityEnable(&spBCEligibility, sample ? (unsigned)atoi(sample) : 16);
   }
   ```
   Desligado por padrão; `SP_BC_ELIG=1` liga e `SP_BC_ELIG_SAMPLE=N` ajusta.
5. Em `converted` (`spbcfallback.m:1054-1127`), dentro de `if (!view)` e depois
   de `info.kind`/`info.requested` estarem definidos (por volta de `1093`),
   chamar:
   ```c
   SPBCEligibilityBegin(&spBCEligibility, &info.eligibility,
       (unsigned long)requested, (unsigned long)texture.textureType,
       texture.width, texture.height, texture.depth,
       texture.mipmapLevelCount, texture.arrayLength, texture.sampleCount);
   ```
   Só texturas raiz BC2/BC3 entram; views e outros formatos são ignorados pela
   biblioteca.
6. Em `uploadBC` (`spbcfallback.m:844`), depois que `SPBCMakeLayout` vencer
   (`spbcfallback.m:862-868`) e antes de `SPBCNextUploadTile` (`869`):
   ```c
   SPBCEligibilityBlocks(&spBCEligibility, &info.eligibility,
       (const uint8_t *)source, layout.row,
       region.origin.x, region.origin.y,
       layout.size.width, layout.size.height, level, slice);
   ```
   `layout.offset` é 0 nesse caminho (`863` passa `0`); `layout.size` já vem
   recortado na borda do mip. `SPBCMakeLayout` exige origem múltipla de 4
   (`spbclayout.c:70-71`), então a biblioteca só vê bordas parciais de recorte.
7. Em `spBCSummary` (`spbcfallback.m:396`), junto do bloco
   `SP_BC_COMPACT` (`532-547`):
   ```c
   if (spBCEligibility.enabled) {
       char line[1024];
       SPBCEligibilityLog(&spBCEligibility, line, sizeof line);
       spBCLog(@"%s", line);
   }
   ```

**Cobertura:** este gancho mede o tráfego de `replaceRegion`/`uploadBC`. Blits
`copyFromBuffer:...toTexture:` (`spbcfallback.m:1527-1620`) também entregam
conteúdo e **não** passam por `uploadBC`; enquanto não houver um gancho em
`stageUpload`/commit, a linha `SP_BC_ELIG` é um limite inferior do que o jogo
envia e um teto do que é opaco. `generateMipmapsForTexture:` é recusado para
compactas (`1770-1781`), então mips gerados não entram na conta.

**Build:** `shims/generated/build.sh:29` lista os `.c` do libspMetal
manualmente. O líder precisa acrescentar `../metal/spbceligibility.c` a essa
linha; sem isso o include do passo 1 não linka no dylib.

### Testes e custo

Comando: `bash shims/metal/tests/run.sh` (cc 15.2.0, x86_64, ASan/UBSan).

Cobertura: blocos opacos, binário e graduado em BC2 e BC3; textura mista;
atualização posterior removendo o crédito estrito; região desalinhada/parcial;
amostragem 1-em-N e stride de linha; buckets de dimensão/mips; sRGB; formato
não suportado; desligado não move contador.

Benchmark de host (`-O1`, 4096 blocos por chamada, 200 chamadas):

```text
SP_BC_ELIG bench blocks=4096 iterations=200 bc2Every1NsPerBlock=20.30 \
  bc2Every8NsPerBlock=6.86 bc3Every1NsPerBlock=30.76 disabledNsPerCall=4.91
```

O custo por bloco é dominado pelos incrementos atômicos; a 20–31 ns/bloco, uma
textura 1024² (65.536 blocos) custa ~1,3–2,0 ms para varrer inteira. Com
`SP_BC_ELIG_SAMPLE=16`, cai para ~1/16 disso. Desligada, a chamada custa ~5 ns
(um teste de `began` e de `enabled`) e não altera contador.
