# BC2/BC3 quality harness (offline)

Marco 2.2 do OFFLINE-01 A2. Este diretório compara a qualidade de BC2/BC3 e de
um candidato de menor memória usando imagens sintéticas, sem dados da Blizzard e
sem alterar o runtime. O marco 2.1 (baseline BC1) também vive aqui.

## Arquivos

- `bcq.py` — geradores, codecs BC1/BC2/BC3 sintéticos, candidato, PSNR/SSIM,
  tabelas e JSON. Só stdlib.
- `test_bcq.py` — testes unitários (`python3 -m unittest discover -s research/bc-quality`).
- `chain.c` — cadeia ponta a ponta BC2/BC3 opaco → BC1 → ASTC 4×4, usando o
  transcode real (`shims/metal/spbcastc.c`) e o decoder independente do teste
  BC1. `build.sh` compila; `./chain` roda.
- `README.md` — este relatório.

## Comandos

```sh
python3 research/bc-quality/bcq.py           # marco 2.1: baseline BC1
python3 research/bc-quality/bcq.py --bc23    # marco 2.2: BC2/BC3 + candidatos
python3 research/bc-quality/bcq.py --bc23 --json
python3 -m unittest discover -s research/bc-quality
sh research/bc-quality/build.sh && research/bc-quality/chain
```

## Imagens e medição

Quatro imagens determinísticas de 64×64 RGBA: gradiente, grade de 1 px a cada
8 px, folhagem com máscara elíptica binária e ruído, e texto/UI com hastes,
bowl e cobertura antialiasada (alfa 0/85/170/255). PSNR e SSIM são calculados em
bytes de 8 bits; o RGB usa só texels com alfa ≥ 128 da referência, porque o RGB
de texels transparentes não é significativo no BC1 punch-through. SSIM usa
janelas 8×8; no RGB, só texels visíveis e janelas com pelo menos 8 amostras.

## Critérios e origem

- **Gate histórico (docs/T009-J-REPORT.md:47):** RGB ≥ 40 dB e erro máximo de
  alfa ≤ 4 (BC2) / ≤ 8 (BC3), medidos contra a referência decodificada em BC.
  Não há limiar de PSNR no `shims/metal/spbcfallback.m`; o código só define
  elegibilidade e política de formato.
- **Problema do gate absoluto:** o próprio BC1 sintético fica em 38,68 dB no
  gradiente e a referência BC2/BC3 fica em 35,69 dB na folhagem. Um gate de
  40 dB absoluto reprovaria o formato que já está em produção. Para um
  candidato que reusa o RGB do BC1, o critério operacional deste estudo é
  **não-regressão** (proposta): RGB ≥ referência − 0,5 dB e SSIM ≥ referência
  − 0,005 no domínio da imagem original, mais o limite de alfa acima.
- **`mask = 0`** (erro de alfa nos texels 0/255) é diagnóstico proposto, não
  um gate histórico; aparece no marco 2.1.

## Layout real e o furo do reuso cru

BC2 e BC3 guardam **alfa nos bytes 0..7 e a metade de cor nos bytes 8..15**
(`SPBCDecodeBlock` em `shims/metal/spbcdecode.c:500-506`). A metade de cor é
sempre decodificada em modo de **quatro cores**, qualquer que seja a ordem de
c0 e c1. O BC1 decide o modo pela ordem: `c0 > c1` é quatro cores; `c0 <= c1`
é três cores/punch-through, e o índice 3 fica transparente.

Reusar os 8 bytes crus, portanto, corrompe blocos reais:

- `c0 < c1`: o BC2/BC3 usa as quatro cores; o BC1 lê três e o índice 3 vira
  transparente. Conserto: trocar os endpoints e remapear 0↔1 e 2↔3 (XOR 1 em
  cada campo de dois bits).
- `c0 == c1`: as quatro cores do BC2/BC3 são iguais, mas no BC1 o índice 3 é
  transparente. Conserto: mapear todos os índices para 0, mantendo os
  endpoints; o índice 0 devolve a cor com alfa 255.
- `c0 > c1`: já é quatro cores; copiar como está.

`fix_bc1_color_block` implementa isso em `bcq.py`, e o teste
`test_c0_below_c1_needs_the_per_block_fix`/`test_c0_equals_c1_needs_the_per_block_fix`
usa blocos montados à mão (como se viessem do jogo) e prova que o reuso cru
difere e o conserto dá RGB idêntico à decodificação BC2/BC3.

## Referências BC2/BC3 e o candidato

BC2/BC3 usam o mesmo bloco de cor BC1 de 8 bytes e mais 8 bytes de alfa; o
encoder sintético usa endpoints min/max e quantização por proximidade. Ele não
é um encoder de produção; serve para gerar a referência que o shim veria.

O candidato é **demover BC2/BC3 opacos para BC1 (4 bpp) com o conserto por
bloco**, e depois seguir o caminho existente do BC1 compacto: BC1 → ASTC 4×4.
Por que difere da T009-I/J: as tentativas anteriores reencodavam BC2/BC3 para
ASTC 4×4 direto (8 bpp) ou 16 bpp empacotado. Aqui não há reencode do RGB: os
8 bytes de cor do jogo são corrigidos bloco a bloco e entregues ao transcode
BC1→ASTC que já existe.

## Resultados

### BC1 demotion (64×64, 1 nível, host)

`bytes` é o total da imagem; BC2/BC3 nativo = 4096 B (8 bpp), demover = 2048 B
(4 bpp), ABGR4 = 8192 B (16 bpp). No A16, porém, BC2/BC3 não são amostrados
nativamente: o fallback atual os decodifica para RGBA8 (32 bpp), que é a
baseline de memória real. O demote já inclui o conserto por bloco.

```text
kind  fixture    format        bpp  bytes   RGBref  SSIMref  alfaMax  RGBorig SSIMorig  status
BC2   gradient   BC1 demote      4   2048      inf    1.000        0    38.68    0.961  approved (fix)
BC2   grid       BC1 demote      4   2048      inf    1.000        0    45.49    1.000  approved (fix)
BC2   foliage    BC1 demote      4   2048    39.69    0.985        0    34.25    0.950  rejected (RGB)
BC2   text       BC1 demote      4   2048    48.39    0.997       85    40.18    0.997  rejected (alpha)
BC3   gradient   BC1 demote      4   2048      inf    1.000        0    38.68    0.961  approved (fix)
BC3   grid       BC1 demote      4   2048      inf    1.000        0    45.49    1.000  approved (fix)
BC3   foliage    BC1 demote      4   2048    39.69    0.985        0    34.25    0.950  rejected (RGB)
BC3   text       BC1 demote      4   2048    48.39    0.997       97    40.18    0.997  rejected (alpha)
```

Referências e concorrentes: BC2/BC3 ref RGB 35,69–45,49 dB; ABGR4 RGB
32,78–35,03 dB (reprovado, 16 bpp); ASTC 4×4 direto T009-J 32,60 dB em
ruído/folhagem e alfa 43/56 no texto (reprovado, 8 bpp).

### Cadeia completa BC2/BC3 opaco → BC1 → ASTC 4×4

Saída de `research/bc-quality/chain` (host, 1 thread; 64×64, slices 1 e 2,
mips 64/32/16/8):

```text
kind fixture  side slices rawRGB rawMax rawA chainRGB chainMax chainA sRGBdB sRGBmax
BC2  gradient 64 1        inf   0   0   61.93   1        0       inf   0
BC2  noise    64 1        inf   0   0   55.10   1        0       inf   0
BC2  leaves   64 1        inf   0   0   55.53   1        0       inf   0
BC3  gradient 64 1        inf   0   0   61.93   1        0       inf   0
BC3  noise    64 1        inf   0   0   54.98   1        0       inf   0
BC3  leaves   64 1        inf   0   0   55.47   1        0       inf   0
```

- **Fidelidade BC1:** nos blocos gerados, `c0 > c1` e o reuso cru já coincide
  (`rawRGB inf`). Nos blocos de jogo montados à mão, o reuso cru difere
  (`c0<c1`: 16 bytes RGB; `c0==c1`: 12 bytes RGB e alfa 0 no índice 3); com o
  conserto, `fixedRGBdiff=0` e `fixedAlpha=255`.
- **ASTC:** RGB 54,98–61,93 dB, erro máximo 1; alfa exato (0). sRGB deu
  `inf/0` neste conjunto (as duas decodificações coincidem nos bytes).
- **Mips:** todos os níveis 64→8 repetem a faixa; 8×8 no gradiente é `inf`.
- **Slices:** 2 slices dão os mesmos números (a cadeia é por bloco).
- **Atualização parcial:** um retângulo de 2×1 blocos em (1,1) foi
  transcodificado e só os dois blocos alvo mudaram: `PASS`.
- **Custo:** 475–531 MPix/s para fix + BC1→ASTC (1024×1024 ×16, host).
- **Memória final:** ASTC 4×4 = 16 B por bloco = **1 B/texel (8 bpp)**. O
  fallback atual do A16 decodifica BC2/BC3 para **RGBA8 = 4 B/texel
  (32 bpp)**; a cadeia dá **4:1** contra essa baseline real. O BC1 compacto
  também termina em 8 bpp, então a cadeia iguala o BC1 compacto (não é melhor
  que ele). Contra BC2/BC3 nativo seria 8 bpp, mas o A16 não tem BC nativo —
  essa não é a baseline de memória do aparelho.

### Teto de memória no log 2342af8

`SP_BC_HIST` em 09:15:17: bc=132 com 137 vivas e 14,0 MiB lógicos; bc=134 com
675 vivas e 131,3 MiB lógicos; total 145,3 MiB. A 4:1, isso vira 36,3 MiB, uma
economia de **~109 MiB (75%)** se **todas** as texturas fossem opacas. É um
teto teórico: o log não diz quantas são opacas e BC3 costuma ter alfa. Nada foi
medido no aparelho.

## Decisão

- **BC1 demotion: APROVADO COM conserto por bloco** para texturas opacas; o
  RGB fica idêntico ao BC2/BC3 e o alfa é 255. Sem o conserto, blocos com
  `c0 <= c1` corrompem.
- **Cadeia completa: APROVADO offline como pesquisa (condicional).** O A16 não
  tem BC nativo e o fallback atual decodifica BC2/BC3 para RGBA8 (4 B/texel,
  32 bpp); a cadeia termina em ASTC 4×4 (1 B/texel, 8 bpp), **75% de economia
  por textura opaca elegível**. Fidelidade: RGB 54,98–61,93 dB, erro máximo 1,
  alfa 0; mips 64→8, slices 1/2 e retângulo parcial 2×1 passam; transcode
  475–531 MPix/s no host. A fração de BC2/BC3 realmente opaca não é conhecida;
  o ganho físico não foi medido.
- **Comparação com o BC1 compacto atual:** o destino é o mesmo ASTC 4×4 de
  8 bpp. A cadeia não é melhor que o BC1 compacto por textura; ela estende o
  mesmo caminho para BC2/BC3 opacos, que hoje ficam em RGBA8 e não usam esse
  compacto.
- **Teto teórico (log 2342af8, 09:15:17):** `SP_BC_HIST` soma bc=132 com 137
  vivas e 14,0 MiB lógicos, e bc=134 com 675 vivas e 131,3 MiB lógicos:
  145,3 MiB no total. Se todas fossem opacas, 145,3 ÷ 4 = 36,3 MiB, uma
  economia de **~109 MiB (75%)**. É teto, não medição: o log não diz quantas
  são opacas e BC3 costuma ter alfa.
- **Reprovado:** alfa binário (folhagem, RGB −1,44 dB), alfa graduado
  (texto, erro 85/97), ABGR4 16 bpp e ASTC 4×4 direto.

## Pré-requisitos de runtime (se algum dia for proposto)

1. **Elegibilidade em todos os mips, slices e arrays.** A textura só pode ser
   demovida se todo o conteúdo for opaco; um único mip ou slice com alfa
   graduado invalida a textura inteira.
2. **Atualizações parciais (`replaceRegion`).** O caminho BC1 compacto exige
   origem e tamanho alinhados a blocos 4×4; uma atualização que cubra parte de
   um bloco-linha precisa ser recusada ou combinada com o bloco existente. O
   teste cobre um retângulo alinhado de 2×1 blocos, não um replace desalinhado.
3. **Custo do scan e memória temporária.** A elegibilidade exige varrer todos
   os blocos (alfa) antes de decidir; o harness não mede esse scan. Ele precisa
   entrar no orçamento de CPU e de memória temporária, e não pode repetir a
   cada upload.
4. **Mudança de formato vista pelo cliente.** O cliente pediu BC2/BC3; o shim
   entrega ASTC 4×4. Views, blits, readback, geração de mips e sRGB precisam
   ser recusados ou traduzidos exatamente como no caminho BC1 compacto
   (`SPBC1CompactEligible` só aceita BC1; aqui seria preciso estender a
   elegibilidade e manter a variante sRGB).
5. **Sem expansão final para RGBA8.** O destino precisa ser ASTC Private e o
   upload precisa passar pelo staging existente; qualquer recusa deve manter o
   caminho RGBA8, não um ASTC incompleto.

## Limitações

- O harness cobre um nível por vez, não a cadeia de mips completa do jogo; a
  elegibilidade por textura precisa valer para todos.
- O encoder de referência é sintético e simples; os números comparam formatos,
  não o encoder do jogo.
- O custo de 475–531 MPix/s é do host; o A16 e o staging não foram medidos.
- Nada aqui foi habilitado no runtime. O BC1 compacto (T009-I) permanece
  intacto.
