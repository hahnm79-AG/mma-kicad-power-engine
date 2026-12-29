# Roadmap — Fábrica Universal de PCB (do zero absoluto à placa pronta)

> **Status:** projeto futuro. Este documento é a arquitetura-alvo, não o estado atual.
> **Escrito em:** 2026-12-28 · **Engine na data:** `80e010b`
> **Objetivo declarado:** um comando leva de requisitos a placa fabricada e verificada,
> para qualquer domínio — de uma colheitadeira a um equipamento espacial.

---

## 1. A tese

A engine hoje é um **auditor excelente com infraestrutura de fabricação**. Para virar
fábrica, falta a metade de cima: transformar *requisitos* em *projeto*. A tese deste
roadmap é que isso é possível **sem** transformar a engine num repositório de domínio,
porque o conhecimento de domínio entra como **dados** (catálogos, perfis, regras,
topologias de referência), nunca como código.

O teste de que a camada está certa: o módulo que sintetiza um conversor buck não pode
conter a string `BTT6030`, nem `colheitadeira`, nem `satélite`.

---

## 2. Estado real hoje (verificado no código, não presumido)

### 2.1 O que já existe e é maduro

| Capacidade | Módulo | Observação |
|---|---|---|
| Portão G1–G10 | `auditor.py`, `kicad_gate.py`, `cam_lvs_gate.py`, `dfx_yield_gate.py`, `emc_esd_gate.py`, `em_si_gate.py`, `netlist_linter.py`, `lvs_checker.py` | o coração da ferramenta |
| Derating / PVT | `derating_engine.py`, `spice_pvt_engine.py` | já referencia NASA EEE-INST-002 |
| IPC-2152 | `ipc2152.py`, `heavy_copper.py` | largura/ampacidade, cobre pesado |
| Térmico 2D + PoF | `experimental_tier1.py` | FD 2D + Engelmaier/IPC-9701 + ISO 16750-3 |
| Roteamento | `router_orchestrator.py`, `freerouting_safe.py`, `dsn_patcher.py`, `plane_fanout.py` | runner anti-zumbi, multi-router, fanout **travado** |
| Vias de retorno | `return_via_stitcher.py` | |
| Fabricação | `fab_pipeline.py`, `render_3d.py` | Gerber/Drill/IPC-D-356A/BOM/CPL/STEP |
| Contratos | `hw_contract.py`, `hw_contract_codegen.py` | header C/C++ com guarda SHA-256 |
| Transação segura | `safe_runner.py`, `fix_safe.py` | snapshot + rollback + `state_hash` |
| **Perfis de missão** | `profiles/*.yaml` | **`aerospace_dal_a`, `medical_iec60601`, `industrial_class2`, `agro_automotive_class3`** |

**O mecanismo multi-domínio já existe.** `profiles/aerospace_dal_a.yaml` já declara
`ipc_class: 3`, `standards: [DO-254 DAL-A, IPC-6012FS, NASA EEE-INST-002, ...]` e política
por estágio NPI (`proto|evt|dvt|pvt`). A fundação para "colheitadeira ou nave" está posta;
o que falta não é o conceito de domínio, é a síntese de projeto.

### 2.2 O que NÃO existe (e foi verificado)

`mma-pcb build-from-spec` **parece** cobrir a etapa 1, mas `spec_to_board.py` gera uma
netlist com **três componentes fixos** (`U1`, `J1`, `C1`) e uma rede por trilho. É um
gerador de demonstração. **Não há motor de posicionamento algum.** Não há seleção de
componentes, síntese de topologia, nem geração/verificação de símbolo e footprint.

### 2.3 Dívida conhecida: duplicação com `pcb_auto_builder`

O `Combine_RetroFit` tem um `pcb_auto_builder` próprio que **reimplementa** export de DSN,
fanout travado e orquestração de FreeRouting — coisas que a engine já tem de forma mais
endurecida (`freerouting_safe` é anti-zumbi; `plane_fanout` respeita RuleAreas e remoção de
ilhas). Em 2026-12-28 foram corrigidos no `pcb_auto_builder` bugs que a versão da engine
provavelmente não tem. **Manter dois roteadores é como a dívida vai cobrar juros.**

---

## 3. Arquitetura-alvo em camadas

A regra de ouro: cada camada só conhece a interface da seguinte, e **nenhuma** conhece o
domínio — o domínio vem de `profiles/` + catálogos.

```
L0  Requisitos        requirements.yaml  (o que a placa precisa fazer)
L1  Arquitetura       power tree, orçamento de I/O, particionamento, barreiras
L2  Seleção de peças  catálogo + estoque + ciclo de vida + nível de qualificação
L3  Síntese elétrica  topologias de referência -> netlist + ERC
L4  Biblioteca física símbolo + footprint + 3D, VERIFICADOS contra datasheet
L5  Posicionamento    orientado a restrições (térmica, EMC, mecânica, teste)
L6  Roteamento        ** já existe, parcialmente **
L7  Verificação       ** já existe: G1-G10 + Térmico 2D + PoF **
L8  Fabricação        ** já existe: fab_pipeline + render_3d **
L9  Teste e entrega   ICT/boundary-scan, HIL, dossiê de conformidade
```

### L0 — Requisitos (`requirements.yaml`)

A entrada do "zero absoluto". Não é o esquemático, é a **intenção**:

```yaml
mission: agro_automotive_class3        # ou aerospace_dal_a
environment:
  t_ambient_c: [-40, 85]
  supply_v: {nom: 12, min: 9, max: 16, transient: load_dump_36v}
  vibration_g_rms: 6.0
  ingress: IP67
functions:
  - {type: digital_in,  count: 48, level: 12V, isolated: false}
  - {type: high_side_out, count: 12, current_a: 4.0, inductive: true}
  - {type: can_fd, count: 2, isolated: [false, true]}
interfaces:
  - {type: connector, family: AMPSEAL, circuits: 35}
constraints:
  max_dimensions_mm: [280, 170]
  layers: 4
  copper_oz: {signal: 2, power: 3}
```

**Decisão de projeto:** `functions` é um vocabulário **fechado e agnóstico**. "12 saídas
high-side de 4 A indutivas" não diz nada sobre colheitadeira; serve igual para um atuador
de satélite. O domínio entra só em `mission`.

### L1 — Síntese de arquitetura

Deriva, sem escolher peça ainda:
- **Árvore de potência**: a partir do consumo de cada função, resolve trilhos, topologia
  (LDO vs buck), margem e dissipação. Base: a skill `power-tree-and-thermal` do usuário.
- **Orçamento de I/O**: casa `functions` com contagem de pinos de MCU, decide expansores.
- **Particionamento**: quantas placas, o que vai em cada uma, o barramento entre elas.
- **Barreiras de isolação**: creepage/clearance por IEC 60664-1 (altitude para aeroespacial).

Saída: `architecture.json`. Auditável — é aqui que um erro custa 10× menos que no layout.

### L2 — Seleção de componentes

O ponto em que "qualquer placa" vira real ou vira fantasia. Precisa de:
- **Catálogo** com parâmetros (não só part number): `V_ds`, `R_ds_on`, `I_rms`, `Rth_ja`,
  encapsulamento, `T_j_max`, tolerância, tempco.
- **Nível de qualificação** por perfil: AEC-Q100/Q101 para automotivo; **para espaço**:
  NASA EEE-INST-002 Level 1/2/3, radiação (TID, SEE), outgassing ASTM E595 (TML ≤ 1,0 %,
  CVCM ≤ 0,1 %), proibição de **tin whisker** (acabamento puro Sn vetado).
- **Disponibilidade e ciclo de vida**: estoque, NRND/EOL, second source obrigatório
  acima de certo DAL.
- **Derating aplicado na escolha**, não depois: o `derating_engine` já sabe julgar; a
  novidade é usá-lo como *filtro de busca*.

> **Lição já aprendida que precisa virar regra aqui:** no `Combine_RetroFit` o
> `BTT6030-2EKA` foi escolhido para 6 A/canal e só na auditoria apareceu que dá
> `Tj = 147,2 °C > 125 °C` (teto real ≈ 4,81 A). Selecionar peça sem passar pelo derating
> é empurrar o erro para o fim da linha.

### L3 — Síntese elétrica

O núcleo intelectual. **Não** é "a IA inventa o circuito": é um repositório de
**topologias de referência parametrizadas**, cada uma com a faixa onde é válida.

```yaml
# topologies/buck_sync_wide_vin.yaml
topology_id: buck_sync_wide_vin
provides: {type: rail, v_out: [3.0, 24.0], i_out: [0.5, 8.0]}
requires: {v_in: [6.0, 60.0]}
reference: "TI SLVAF29 / LMR380xx datasheet fig. 7-1"
mandatory_nets: [VIN, SW, BOOT, FB, EN, GND, EP]   # EP obrigatório e aterrado
rules:
  - "EP deve conectar a GND"                        # ver nota abaixo
  - "C_in a <= 2 mm do pino VIN"
  - "laço de entrada minimizado antes do roteamento"
```

> **Duas lições do `Combine_RetroFit` que viram regra obrigatória de topologia:**
> 1. O **pad térmico exposto (EP)** do `LMR38020-Q1` ficou **solto nas 5 placas** — o
>    comentário do código dizia "EP(9)=GND" e nenhum gerador conectava. Topologia precisa
>    declarar pinos obrigatórios e o ERC precisa reprovar pino térmico flutuante.
> 2. O `PESD1CAN` é array de **3 pinos com terra comum** (1=CAN_H, 2=GND, 3=CAN_L) e foi
>    usado como TVS de 2 pinos nas 5 placas — o pino 2, que é GND, cabeado ao CAN_L.
>    **A proteção de ESD do CAN ficou sem caminho para terra.** Topologia tem de declarar
>    a contagem e função de pinos, e L4 tem de conferir contra o datasheet.

### L4 — Biblioteca física verificada

Onde a maior parte dos defeitos silenciosos nasce. Precisa de:
- Geração de símbolo e footprint a partir de uma **descrição de encapsulamento**
  (IPC-7351 para land pattern), com densidade por perfil (Class 3 = nominal/máximo).
- **Verificação cruzada contra o datasheet**: contagem de pinos, nome e função por pino.
  Era exatamente isso que faltava nos dois casos acima.
- Modelo 3D para a checagem mecânica.

### L5 — Posicionamento orientado a restrições

Não existe hoje. Requisitos reais derivados da experiência desta semana:
- **Fluxo passante de proteção**: o gate G6 mede a distância *perpendicular* do TVS à reta
  conector→CI. Então o posicionamento tem de colocar a proteção **na reta**, antes do CI.
  Isso é restrição de placement, não de roteamento.
- **Laços críticos**: `C_in` de buck, decoupling, laço de comutação — distância máxima
  declarada pela topologia.
- **Térmica**: peças dissipativas afastadas; pour térmico quando `Rth_ja` exigir.
- **Escape de pino**: um pad de 0,60 mm com vizinhos a 1,27 mm **não comporta** trilha de
  1,00 mm. O placement tem de saber disso e pré-colocar dog-bone (L6 já tem
  `plane_fanout`).
- **Mecânica e teste**: furos, altura de componente, acesso a ponto de teste.

### L6 — Roteamento (consolidar, não reescrever)

Mover para cá o que o `pcb_auto_builder` faz e a engine ainda não tem, e **matar a
duplicação**. Lições que precisam virar teste de regressão da engine:
- As netclasses do KiCad 10 vivem no **`.kicad_pro`**, não no `.kicad_pcb`. Um
  `LoadBoard()` avulso **perde todas** e o `.dsn` sai com uma classe única de 0,25 mm —
  o roteador nunca vê a largura de potência. Reaplicar as netclasses antes do export.
- O stub do fanout tem de respeitar o mínimo do `.kicad_dru` que a própria ferramenta
  escreve (um stub fixo de 0,20 mm violava a regra de 0,30 mm).
- **A placa roteada tem de voltar para o repositório.** Gerar Gerber do diretório de build
  sem promover o `.kicad_pcb` faz uma placa fechar DRC 0/0/0/0 e toda auditoria seguir
  lendo a versão antiga.
- O FreeRouting é **estocástico**: busca limitada e explícita de rotas (N finito), nunca
  laço infinito — e o resíduo que não fecha costuma ser **estrutural**, não sorte.

### L7–L8 — Verificação e fabricação (já existem)

Acrescentar para classe espacial:
- IPC-6012 **Class 3/A** (aeroespacial) além de Class 3.
- Cupons de qualificação, seções metalográficas, coupon de via.
- Conformal coating e staking como entidade do projeto (ISO 16750-3 / NASA-STD-8739).

### L9 — Teste e entrega

O "entregar pronta" só é verdade com:
- **Geração de teste**: cobertura ICT a partir da netlist, cadeia JTAG/boundary-scan,
  pontos de teste como restrição de placement (volta em L5).
- **Dossiê de conformidade**: matriz de rastreabilidade requisito → net → teste.
  É o que DO-254 e ECSS exigem e o que transforma "placa" em "placa entregável".
- Pedido de fabricação e montagem, e inspeção de recebimento.

---

## 4. Plano por fases

| Fase | Entrega | Por que nesta ordem |
|---|---|---|
| **F1** | Consolidar L6: mover roteamento do `pcb_auto_builder` para a engine, com as 4 lições da §L6 como teste de regressão | elimina a duplicação antes que ela cresça; risco baixo, ganho imediato |
| **F2** | L4: geração + **verificação contra datasheet** de símbolo/footprint | é onde nascem os defeitos silenciosos mais caros (EP solto, PESD1CAN) |
| **F3** | L5: motor de posicionamento por restrições | destrava os gates G5/G6 de forma determinística, hoje feitos à mão |
| **F4** | L2: catálogo com derating como filtro de busca | impede a escolha errada de peça (caso BTT6030) |
| **F5** | L3: repositório de topologias de referência | o salto conceitual; só faz sentido com F2/F4 prontos |
| **F6** | L1 + L0: síntese de arquitetura e `requirements.yaml` | o "zero absoluto" de verdade |
| **F7** | L9: geração de teste e dossiê de conformidade | o "entregar pronta" |

---

## 5. Limites honestos

Um documento de visão que não diz o que **não** dá para automatizar é propaganda. Três
limites reais:

1. **Topologia inédita.** A engine pode compor e dimensionar topologias conhecidas com
   rigor sobre-humano. Ela não inventa um conversor novo. Para "qualquer placa" isso
   significa: cobertura = tamanho do repositório de topologias. É trabalho de curadoria
   contínua, não um marco que se fecha.
2. **Elicitação de requisitos.** Alguém tem de dizer o que a placa precisa fazer e em que
   ambiente. Um `requirements.yaml` errado produz uma placa impecavelmente errada — e
   rápido.
3. **Validação física.** Nenhum solver substitui câmara térmica, ensaio de EMC em câmara
   anecoica, vibração e ensaio de vida. A engine entrega uma placa que **deve** passar;
   quem diz que passou é o laboratório. Para classe espacial isso não é detalhe: é a maior
   parte do custo e do cronograma.

O que a ferramenta pode legitimamente prometer: **nenhum defeito conhecido escapa em
silêncio.** A semana de 2026-12-28 mostrou o valor disso — seis mecanismos distintos
faziam defeito real ser reportado como zero. Fechar essa classe de falha vale mais do que
qualquer automação a mais.

---

## 6. Princípio inegociável que vem junto

Todo item deste roadmap herda a regra que já governa a engine: **fail-closed, zero
maquiagem**. Especificamente, e com base no que de fato aconteceu:

- Zero placeholder reportado como medição (o DRC nunca pode retornar `0` sem ter rodado).
- Zero falso positivo tolerado por conveniência (o parser de zonas casava `(zone_connect`).
- Correção sempre na fonte, nunca no relatório.
- Um limite só muda com justificativa física escrita; afrouxar para passar é proibido.
