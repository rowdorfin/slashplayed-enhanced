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
