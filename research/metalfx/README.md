# MetalFX Spatial — feasibility study

Marco 2.4 do OFFLINE-01 A2. Estudo apenas: nada foi compilado, habilitado ou
medido no aparelho. O objetivo é decidir se vale um protótipo isolado e qual
seria o custo.

## O que o MetalFX Spatial é

`MTLFXSpatialScaler` aumenta uma textura de cor de entrada para uma saída
maior, analisando apenas a imagem (sem depth nem motion vectors). É a opção
quando o jogo não expõe buffers de movimento; o `MTLFXTemporalScaler` exigiria
cor, depth e motion vectors que o cliente não entrega ao shim.

Disponibilidade declarada: iOS/iPadOS 16+, macOS 13+, visionOS 1+.
O suporte por dispositivo é consultado com
`+[MTLFXSpatialScalerDescriptor supportsDevice:]`; a documentação não fixa
uma família de GPU, então o A16 precisa ser confirmado no aparelho. Fontes:
<https://developer.apple.com/documentation/metalfx/mtlfxspatialscaler>,
<https://developer.apple.com/documentation/metalfx/mtlfxspatialscalerdescriptor>.

## Configuração mínima

O descritor pede:

- `inputWidth`, `inputHeight` — resolução de renderização.
- `outputWidth`, `outputHeight` — resolução do drawable.
- `colorTextureFormat`, `outputTextureFormat` — formatos de cor.
- `colorProcessingMode` — perceptual (sRGB) ou linear.

Depois, `makeSpatialScaler(device:)` cria o efeito e `encode(commandBuffer:)`
o executa. A instância deve ser criada no launch ou quando a resolução muda,
não por frame.

Formatos de cor usuais em exemplos da Apple: `BGRA8Unorm`,
`BGRA8Unorm_sRGB` e `RGBA16Float`; a lista exata precisa ser validada com o
descritor e a Metal Feature Set Tables
(<https://developer.apple.com/metal/Metal-Feature-Set-Tables.pdf>). O modo
perceptual combina com UI/SDR em sRGB; o linear combina com HDR em
`RGBA16Float` antes do tonemap.

## Ponto da cadeia (o problema principal)

O shim intercepta `MTLCommandBuffer`, texturas e blits, mas **não tem rótulo
de passe**: `SP_RT_TOP` só vê dimensão, formato, storage e usage, e a T009-D1
já registra que o passe ou o rótulo é necessário para identificar a função
(`shims/metal/T009-D1.md:13`). O cliente desenha o HUD/UI no mesmo drawable
do mundo; portanto:

- Aplicar MetalFX no **drawable final** escala também texto, ícones e barras —
  perda de nitidez no HUD, inaceitável para o A16.
- Aplicar no **pass de cena**, antes da composição da UI, exige separar os
  passes ou redirecionar o alvo de cena para uma textura de menor resolução.
  O shim não faz isso hoje; ele não escolhe o tamanho dos RTs do jogo
  (`spbcfallback.m:1206` apenas observa/registra).
- Usar o `RenderScale` existente para baixar a resolução é a única alavanca
  sem tocar no grafo, mas ele já reduz o frame inteiro, incluindo a UI, e o
  cliente faz o próprio upscale. Substituir esse upscale por MetalFX exigiria
  identificar o blit final.

**Conclusão do ponto da cadeia:** sem um passe de UI separado ou um rótulo de
recurso, o MetalFX não pode ser inserido com segurança. Qualquer protótipo
teria de provar primeiro que consegue separar cena e HUD.

## Texturas e memória estimada

Além da textura de entrada (que já existe), o efeito precisa de uma saída na
resolução do drawable e de estado interno do scaler (não documentado).

| Item | Dimensão | Formato | Bytes |
| --- | --- | --- | ---: |
| Entrada (já existe) | 1280×619 | BGRA8 | 3.169.280 (3,02 MiB) |
| Saída nova | 2560×1238 | BGRA8 | 12.677.120 (12,09 MiB) |
| Saída nova | 2560×1238 | RGBA16Float | 25.354.240 (24,18 MiB) |
| Saída em duplo buffer | 2560×1238 | BGRA8 / RGBA16Float | 24,2 / 48,4 MiB |
| Estado interno | — | — | desconhecido; medir no aparelho |

Cenário mínimo: +12,09 MiB (BGRA8, sem duplo buffer), contra um footprint de
2–4 GiB. Não é o gargalo de memória; o custo real é GPU (um passe extra), a
sincronização e o risco visual no HUD.

## Sincronização

- `encode` precisa rodar depois que a textura de entrada estiver completa;
  dentro do mesmo `MTLCommandBuffer`, a ordem dos encoders já garante isso.
- A saída precisa estar pronta antes da composição da UI/present. Se a UI for
  desenhada no mesmo command buffer, ela deve vir depois do scaler e ler a
  saída; se estiver em outro command buffer, é preciso event/fence.
- O shim hoje não reordena passes; inserir o scaler no meio do grafo exige
  conhecer a ordem real, que não está disponível.

## Impacto no HUD

- Se o scaler cobrir o frame inteiro: texto/UI perdem definição. O A16 roda a
  1280×619 ou 2560×1238 com fontes pequenas; o dano é visível.
- Se a UI for desenhada depois, em resolução nativa: sem impacto no HUD, mas
  o custo de GPU da UI não diminui e o ganho fica restrito à cena.
- Alternativa temporal: melhor qualidade, mas exige motion vectors e depth;
  o cliente não os expõe ao shim. Descartada para esta fase.

## Recomendação

**Não propor protótipo agora.** A implementação exige identificar e separar o
passe de cena do passe de UI, o que o shim não consegue fazer com a
instrumentação atual. Um protótipo cego no drawable final degradaria o HUD e
não teria como medir o ganho de forma isolada. Se o tema voltar:

1. Coletar `SP_RT_TOP` com dimensões, formatos e usage para localizar o RT de
   cena e o de composição.
2. Confirmar `supportsDevice` no A16 e os formatos aceitos.
3. Só então um experimento opt-in, desligado por padrão, com `RenderScale`
   0,5, scaler no passe de cena e UI nativa depois; medir FPS/p95, memória e
   nitidez do HUD.
4. Rollback imediato se o HUD perder definição ou se a ordem dos passes não
   puder ser garantida.

Nada foi habilitado. O BC1 compacto e os caminhos atuais permanecem intactos.
