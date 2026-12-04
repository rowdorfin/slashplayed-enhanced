# BC2/BC3 quality harness (offline)

Marco 2.2 do OFFLINE-01 A2. Este diretório compara a qualidade de BC2/BC3 e de
um candidato de menor memória usando imagens sintéticas, sem dados da Blizzard e
sem alterar o runtime. O marco 2.1 (baseline BC1) também vive aqui.

## Arquivos

- `bcq.py` — geradores, codecs BC1/BC2/BC3 sintéticos, candidato, PSNR/SSIM,
  tabelas e JSON. Só stdlib.
- `test_bcq.py` — testes unitários (`python3 -m unittest discover -s research/bc-quality`).

## Comandos

```sh
python3 research/bc-quality/bcq.py           # marco 2.1: baseline BC1
python3 research/bc-quality/bcq.py --bc23    # marco 2.2: BC2/BC3 + candidatos
python3 research/bc-quality/bcq.py --bc23 --json
python3 -m unittest discover -s research/bc-quality
```

## Imagens e medição

Quatro imagens determinísticas de 64×64 RGBA: gradiente, grade de 1 px a cada
8 px, folhagem com máscara elíptica binária e ruído, e texto/UI com hastes,
bowl e cobertura antialiasada (alfa 0/85/170/255). PSNR e SSIM são calculados em
bytes de 8 bits; o RGB usa só texels com alfa ≥ 128 da referência, porque o RGB
de texels transparentes não é significativo no BC1 punch-through. SSIM usa
janelas 8×8; no RGB, só texels visíveis e janelas com pelo menos 8 amostras.

## Critérios e origem

- **Gate histórico (T009-J-REPORT.md:47):** RGB ≥ 40 dB e erro máximo de alfa
  ≤ 4 (BC2) / ≤ 8 (BC3), medidos contra a referência decodificada em BC.
  Não há limiar de PSNR no `shims/metal/spbcfallback.m`; o código só define
  elegibilidade e política de formato. O gate de 40 dB veio do relatório da
  T009-J.
- **Problema do gate absoluto:** o próprio BC1 sintético fica em 38,68 dB no
  gradiente e a referência BC2/BC3 fica em 35,69 dB na folhagem. Um gate de
  40 dB absoluto reprovaria o formato que já está em produção. Por isso, para
  um candidato que reusa o RGB do BC1, o critério operacional deste estudo é
  **não-regressão** (proposta): RGB ≥ referência − 0,5 dB e SSIM ≥ referência
  − 0,005 no domínio da imagem original, mais o limite de alfa acima.
- **`mask = 0`** (erro de alfa nos texels 0/255) é diagnóstico proposto, não
  um gate histórico; aparece no marco 2.1.

## Referências BC2/BC3 e o candidato

BC2/BC3 usam o mesmo bloco de cor BC1 de 8 bytes e mais 8 bytes de alfa; o
encoder sintético usa endpoints min/max e quantização por proximidade. Ele não
é um encoder de produção; serve para gerar a referência que o shim veria.

O candidato é **demover BC2/BC3 para BC1 (4 bpp)**:

- **Textura opaca (alfa todo 255):** reusa os 8 bytes de cor do BC2/BC3, byte a
  byte, e descarta a metade de alfa. RGB e alfa ficam exatos.
- **Alfa binário (só 0/255):** reencoda os blocos com BC1 punch-through; o alfa
  fica exato, mas o RGB visível pode regredir porque o punch-through usa três
  cores em vez de quatro.
- **Alfa graduado:** não é elegível; a tabela mostra o resultado forçado só
  para documentar a rejeição.

Por que difere da T009-I/J: as tentativas anteriores reencodavam BC2/BC3 para
um contêiner novo (ASTC 4×4 direto, 8 bpp) ou para 16 bpp empacotado
(ABGR4/A1BGR5/B5G6R5). Este candidato não troca de contêiner nem reencoda o
RGB no caso opaco: ele remove a metade de alfa que é comprovadamente
desnecessária. É o único caminho abaixo de 8 bpp que preserva o RGB existente
sem perda.

## Resultados (64×64, 1 nível, host)

`bytes` é o total da imagem; BC2/BC3 = 4096 B (8 bpp), demover = 2048 B
(4 bpp), ABGR4 = 8192 B (16 bpp). A economia da demolição é 2048 B por imagem
(50%) quando elegível.

```text
kind  fixture    format        bpp  bytes   RGBref  SSIMref  alfaMax  RGBorig SSIMorig  status
BC2   gradient   BC1 demote      4   2048      inf    1.000        0    38.68    0.961  approved
BC2   grid       BC1 demote      4   2048      inf    1.000        0    45.49    1.000  approved
BC2   foliage    BC1 demote      4   2048    39.69    0.985        0    34.25    0.950  rejected (RGB regression)
BC2   text       BC1 demote      4   2048    48.39    0.997       85    40.18    0.997  rejected (graded alpha)
BC3   gradient   BC1 demote      4   2048      inf    1.000        0    38.68    0.961  approved
BC3   grid       BC1 demote      4   2048      inf    1.000        0    45.49    1.000  approved
BC3   foliage    BC1 demote      4   2048    39.69    0.985        0    34.25    0.950  rejected (RGB regression)
BC3   text       BC1 demote      4   2048    48.39    0.997       97    40.18    0.997  rejected (graded alpha)
```

Referências e concorrentes (mesma execução):

```text
BC2/BC3 ref: RGB 35,69–45,49 dB, alfa 0 para opaco/binário.
ABGR4:      RGB 32,78–35,03 dB (reprovado); 16 bpp, 8192 B.
ASTC 4x4:   T009-J mediu 32,60 dB em ruído/folhagem e alfa 43/56 em texto/UI
            (reprovado); 8 bpp, 4096 B, sem ganho sobre BC2/BC3.
```

## Decisão

- **Aprovado:** demover BC2/BC3 **opacos** para BC1, 4 bpp, com igualdade
  byte a byte de RGB e alfa. É o único candidato abaixo de 8 bpp aprovado.
- **Reprovado:** demover alfa binário; na folhagem o RGB caiu de 35,69 para
  34,25 dB e o SSIM de 0,966 para 0,950 na imagem original (−1,44 dB, −0,016),
  acima da tolerância proposta. Pode ser reavaliado por textura, mas não como
  regra geral.
- **Reprovado:** alfa graduado (texto/UI); erro máximo 85 (BC2) / 97 (BC3),
  muito acima de 4/8.
- **Reprovado:** ABGR4 e ASTC 4×4 direto, como na T009-J.

## Limitações

- A elegibilidade de textura opaca precisa valer para **todos** os mips, slices
  e atualizações futuras; a decisão no `newTexture` não pode olhar só o
  primeiro upload. É o mesmo risco estrutural apontado na T009-J.
- O harness cobre um nível de mip. A cadeia completa e o custo de padding do
  Metal ficam para a validação no aparelho.
- O encoder de referência é sintético e simples; os números comparam formatos,
  não o encoder do jogo.
- Nada aqui foi habilitado no runtime. O BC1 compacto (T009-I) permanece
  intacto.
