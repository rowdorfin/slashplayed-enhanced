# Render targets and intermediate buffers — inventory (theoretical)

Marco 2.3 do OFFLINE-01 A2. O objetivo é listar o que o shim já mede, com
bytes por alvo e oportunidades de economia **teóricas**. Nada aqui foi
habilitado ou medido no aparelho. As dimensões reais vêm dos logs
(`SP_RT_TOP`, `SP_BC_HIST`, `SP_MEM`); sem eles, os números abaixo são contas
de tamanho, não observações.

## O que o shim registra (e o que ele não controla)

- `shims/metal/spbcfallback.m:128` — `spBCTrackRenderTarget` guarda a maior
  área de render target.
- `shims/metal/spbcfallback.m:157` — `spBCRecordRenderTarget` classifica
  `RenderTarget` e formatos de depth/stencil por largura × altura, formato,
  storage e usage, e soma `allocatedSize` em `SP_RT_HIST`.
- `shims/metal/spbcfallback.m:1211`, `:1214`, `:1248`, `:1271`, `:1294` —
  os caminhos `newTexture`, heap, IOSurface e buffer-alias chamam o registro.
  O shim **não** escolhe o formato nem o tamanho de RTs do jogo; ele só
  observa.
- `shims/metal/spbcfallback.m:234` e `:255` — buffers são somados
  (`allocatedSize`; NoCopy usa `length`), sem histograma por buffer.
- `shims/metal/spbcfallback.m:433` — `device.currentAllocatedSize` fecha a
  conta do dispositivo; `:520` soma texturas standalone, buffers, staging e
  heaps em `metalTracked`.
- `shims/metal/spbcstaging.h:9` — teto suave de staging de 128 MiB;
  `spbcfallback.m:103` — cache de scratch de 64 KiB × 4 threads (até 256 KiB);
  `spbcfallback.m:1443` — staging em `MTLResourceStorageModeShared`.
- `shims/metal/T009-D1.md:13` descreve `SP_RT_HIST`/`SP_RT_TOP` e alerta que
  o passe ou o rótulo do recurso é necessário para identificar a função.

## Inventário por classe (contas, não medições)

`bytes = largura × altura × bytesPorTexel × níveis` (a cadeia de mips
completa acrescenta ~1/3; MSAA multiplica por amostras; arrays por slices).

| Classe | Dimensão de exemplo | Formato | Bytes por alvo | Origem do exemplo |
| --- | --- | --- | ---: | --- |
| Drawable / color | 2560×1238 | BGRA8 4 B | 12.677.120 (12,09 MiB) | HANDOFF, T009-CDE: drawable 2560×1238 |
| Depth do drawable | 2560×1238 | Depth32Float 4 B | 12.677.120 (12,09 MiB) | mesma dimensão |
| Color HDR intermediário | 2560×1238 | RGBA16Float 8 B | 25.354.240 (24,18 MiB) | hipótese de passe HDR; confirmar no `SP_RT_TOP` |
| Depth/MSAA 4× | 2560×1238 | 4 amostras | 4× o alvo | só se o jogo pedir MSAA; `MSAAQuality=0` no A16 |
| Shadow/atlas candidato | 4096×4096 | R32Float 4 B | 67.108.864 (64 MiB) | HANDOFF/T009-CDE citam RT 4096² R32Float; papel não confirmado |
| Depth do shadow | 4096×4096 | Depth32Float 4 B | 67.108.864 (64 MiB) | se o mesmo passe tiver depth |
| Quatro cascatas 4096² | 4 × 4096² | R32Float | 268.435.456 (256 MiB) | hipótese; depende do número de cascatas |
| Textura BC1 fallback | 512×512 | RGBA8 4 B | 1.048.576 (1 MiB) | T009-I: 830 MiB em BC1→RGBA8 |
| Mesma textura em ASTC 4×4 | 512×512 | 1 B/texel | 262.144 (256 KiB) | T009-I: razão 4:1 |
| Textura BC1 256² / 128² | 256² / 128² | RGBA8 | 256 KiB / 64 KiB | T009-I |
| Staging (teto suave) | — | Shared | 134.217.728 (128 MiB) | `spbcstaging.h:9` |
| Scratch por thread | — | bytes | 65.536 (64 KiB) × 4 | `spbcfallback.m:103` |
| Buffers do jogo | — | vários | soma em `gameStandaloneBufferAllocatedBytes` | `spbcfallback.m:502`; sem histograma |

Uma textura 512² com dois níveis (512² + 256²) custa 1.310.720 B em RGBA8 e
327.680 B em ASTC (T009-I/BC-ASTC.md). A conta de mips não é 4/3 exato quando
a borda não é múltipla de 4.

## Oportunidades de economia (todas teóricas)

1. **RenderScale menor (CVar existente).** O drawable, o depth e qualquer
   intermediário em resolução de tela caem com o quadrado da escala. De
   2560×1238 para 1280×619, cada alvo de 12,09 MiB vira ~3,02 MiB (−75%).
   Se o perfil já usa 0,5, não há ganho adicional. Fonte: `RenderScale` em
   `apps/client/spgraphics.h:146` (Low Memory já usa 0,5).
2. **Sombras desligadas (CVar existente).** Se o RT 4096² for shadow map,
   `graphicsShadowQuality=0` pode evitar 64 MiB por alvo (ou 256 MiB em quatro
   cascatas). O papel do RT não está confirmado; `SP_RT_TOP` com depth +
   ShaderRead é o candidato. Fonte: `apps/client/spgraphics.h:147`.
3. **Depth16Unorm em vez de Depth32Float.** Metade dos bytes de depth
   (12,09 → 6,04 MiB por alvo de tela; 64 → 32 MiB no 4096²). Exige provar
   precisão suficiente e que o jogo não lê depth como float; não propor sem
   teste visual e de artefatos. Nenhuma CVar controla isso.
4. **Storage memoryless para RTs transitórios.** Em iOS, um RT que só existe
   dentro do tile pode usar `MTLStorageModeMemoryless` e não ocupar DRAM.
   Economia potencial = bytes do depth/MSAA transitório. Risco alto: o shim
   não sabe se o jogo lê o RT depois; só com rótulo de passe ou captura de
   dependências.
5. **Aliasing de heap.** Se o jogo aloca RTs em heaps sem alias, reusar
   memória entre passes economiza; o shim não controla o grafo. Sem prova,
   não mexer.
6. **BC1 compacto (já entregue).** 4:1 em BC1 elegível, ~479 MiB observados
   no iPad (T009-J/HANDOFF). Não é deste marco.
7. **Demover BC2/BC3 opacos para BC1 (marco 2.2).** A baseline real do A16 é
   o fallback atual: BC2/BC3 são decodificados para **RGBA8 = 4 B/texel
   (32 bpp)** (`docs/T009-J-REPORT.md:12`). Com o conserto por bloco, a metade
   de cor vira BC1 e segue para ASTC 4×4 = 1 B/texel (8 bpp): **75% de economia
   por textura opaca elegível**. No log 2342af8, 09:15:17, `SP_BC_HIST` soma
   bc=132 com 137 vivas e 14,0 MiB lógicos, e bc=134 com 675 vivas e 131,3 MiB
   lógicos: 145,3 MiB. Se todas fossem opacas, 145,3 ÷ 4 = 36,3 MiB, um teto
   teórico de **~109 MiB (75%)**; a fração opaca não é conhecida e BC3 costuma
   ter alfa, então isso não foi comprovado fisicamente. O destino é o mesmo
   ASTC 4×4 de 8 bpp do BC1 compacto: a cadeia iguala o BC1 compacto por
   textura e estende o caminho para BC2/BC3 opacos, que hoje ficam em RGBA8.
   Status: aprovado offline como pesquisa (condicional). Ver
   `research/bc-quality/README.md`.
8. **Pool de staging.** Já medido e rejeitado na T009-CDE (+60 MiB). Não
   repetir.

## Recomendação do marco 2.3

- Não alterar o runtime. A coleta necessária já existe: `SP_RT_TOP`,
  `SP_BC_HIST bc=132..135`, `SP_MEM`, `SP_BC_STAGING`, `SP_BC_BATCH`.
- Priorizar a leitura de `SP_RT_TOP` com `depth` + `ShaderRead` (shadow) e
  comparar `graphicsShadowQuality=0` contra o padrão; só depois estimar
  economia de verdade.
- Tratar as linhas 1–5 como hipóteses: a única com CVar existente e sem
  mudança de formato é a resolução (`RenderScale`); as demais exigem
  intervenção no formato/storage e não têm prova de segurança.
- Nenhum preset novo é habilitado aqui; as propostas ficam no marco 2.5.
