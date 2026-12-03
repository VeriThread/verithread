# Terminal-Bench 4.1 — Task Index

All 66 tasks in Terminal-Bench 4.1 (the version used in the Artificial Analysis Intelligence Index v5.0.2). Each task lives in `tasks/<name>/` with its real `instruction.md` and `task.toml` from the harbor-framework/terminal-bench dataset, plus a `work/` folder for the work done on it.

## Categories

- Software: 18
- Science: 14
- ML: 11
- Operations: 9
- Hardware: 5
- Security: 5
- Media: 4

## Tasks

| Task | Category | Subcategory | Expert hours | What it asks |
|---|---|---|---|---|
| [atrx-vep-crispr](tasks/atrx-vep-crispr/instruction.md) | Science | Biology | 7.0 | You are provided with a region of genomic DNA representing the human ATRX locus plus sequence context upstream and downstream of it, coding |
| [batched-eval-parity](tasks/batched-eval-parity/instruction.md) | ML | Evaluation | 24.0 | Repair `/app/evalbench/evaluate.py` and its supporting modules so batched evaluation matches the single-example semantics of the local model |
| [biped-contact-dynamics](tasks/biped-contact-dynamics/instruction.md) | Science | Robotics | 5.0 | Implement a PyDrake biped trajectory generator at `/app/submission/solve.py` and produce the visible trajectory files `/app/results/walk.npz |
| [bun-sourcemap-leak](tasks/bun-sourcemap-leak/instruction.md) | Software | Systems | 1.5 | Fix the Bun/TypeScript app's production release pipeline, which currently leaks private source provenance through generated artifacts, so `b |
| [cad-model](tasks/cad-model/instruction.md) | Hardware | CAD | 2 | I'd like you to output a STEP file in `/app/out.step` which contains the object described by the 2d schematic in `/app/schematic.png`. |
| [cargo-flight-dispatch](tasks/cargo-flight-dispatch/instruction.md) | Operations | Logistics | 2.5 | A cargo airline's flight dispatch planner has been producing incorrect results since the last software update. Pilots report fuel estimates |
| [coq-block-bound](tasks/coq-block-bound/instruction.md) | Science | Math | 16 | A Coq project is at `/app/`. The file `/app/Main.v` declares an abstract type `Triangle`, an abstract type `Path`, predicates `triangle_vali |
| [ctr-optimization](tasks/ctr-optimization/instruction.md) | Operations | Marketing | 4.8 | You are managing an ad campaign on a website over a simulated 48 hour period (each simulated hour lasts 360 seconds). The campaign runs on a |
| [cumulative-layout-shift](tasks/cumulative-layout-shift/instruction.md) | Software | Frontend | 6 | Eliminate cumulative layout shift from the website at `/app/barber-shop-site/`. You may change, replace, inline, or neutralize layout-shifti |
| [data-anonymization](tasks/data-anonymization/instruction.md) | Software | Data engineering | 24 | Build a CLI tool at `/app/anon.py` that anonymizes the related CSV files in `/app/input` according to `/app/policy.yaml` and writes the anon |
| [distributed-dedup](tasks/distributed-dedup/instruction.md) | Software | Systems | 10 | Implement a distributed near-duplicate document deduplication pipeline on Apache Spark. Given a corpus of documents, find all pairs whose sh |
| [embedding-drift-monitor](tasks/embedding-drift-monitor/instruction.md) | ML | Inference | 5 | The embedding drift monitor at `/app/drift_monitor/` compares incoming embedding windows against a reference baseline using KS, PSI, and MMD |
| [fin-saccr-rwa](tasks/fin-saccr-rwa/instruction.md) | Operations | Finance | 8.0 | I run counterparty-credit-risk capital on our trading book and I need a clean SA-CCR recalculation for two open netting sets as of COB 2025/ |
| [foodstuff-beta-activity](tasks/foodstuff-beta-activity/instruction.md) | Science | Chemistry | 1.5 | To determine the beta activity concentration in a foodstuff, a 1 mL aliquot from the prepared sample solution was measured in a scintillatio |
| [formal-crypto](tasks/formal-crypto/instruction.md) | Security | Cryptography | 3 | Write a self-contained, standalone Sage script at `/app/solve.sage` that implements a reconstruction algorithm for plaintext for a second sy |
| [fp8-rmsnorm-gemm](tasks/fp8-rmsnorm-gemm/instruction.md) | ML | Kernels | 12.0 | Write a fused, batched bf16 RMSNorm + fp8 GEMM CUDA kernel for H100 (sm_90a). The kernel normalizes a bf16 activation tensor with RMSNorm, q |
| [freecad-impeller](tasks/freecad-impeller/instruction.md) | Hardware | CAD | 2.0 | Write a FreeCAD Python script at /app/answer.py that saves two parametric FCStd files next to the script: |
| [freecad-platform-drawing](tasks/freecad-platform-drawing/instruction.md) | Hardware | CAD | 1.5 | Write a FreeCAD Python script at /app/build_part.py that saves the part shown in the engineering drawing at /app/e0fe7718e6.png to /app/part |
| [freecad-spring-clip](tasks/freecad-spring-clip/instruction.md) | Hardware | CAD | 2.0 | Write a FreeCAD Python script at /app/answer.py that saves two parametric FCStd files next to the script: |
| [freight-dispatch-shift](tasks/freight-dispatch-shift/instruction.md) | Operations | Logistics | 4.0 | Build a stateful `dispatch` CLI for the construction-materials shift packet in `/app/packet`. The executable must be available at `/workspac |
| [glycan-ms2-elucidation](tasks/glycan-ms2-elucidation/instruction.md) | Science | Chemistry | 5.0 | You are given high-resolution negative-ion LC-MS/MS data for an unknown **IgG N-glycan**. Your job is to interpret that data and report five |
| [gsea-proteomics](tasks/gsea-proteomics/instruction.md) | Science | Biology | 4.0 | Quantitative proteomics expression data is located at `/app/data/Full_dataset_curated.xlsx`. The dataset contains ten groups (n = 3 replicat |
| [heat-pump-warranty](tasks/heat-pump-warranty/instruction.md) | Operations | Claims | 4.0 | Create the correct final decisions for every open row in `/app/packet/claim_export.csv`. Use the local files in `/app/packet` as the only so |
| [hof-topology-interpenetration](tasks/hof-topology-interpenetration/instruction.md) | Science | Chemistry | 8.0 | Determine the topology, the degree of interpenetration, and the average internodal distance of the hydrogen-bonded organic frameworks (HOFs) |
| [html-js-filter](tasks/html-js-filter/instruction.md) | Security | AppSec | 0.75 | Create a python file /app/filter.py that removes JavaScript from HTML files to prevent XSS attacks. You should preserve as much of the HTML |
| [interleaved-vigenere](tasks/interleaved-vigenere/instruction.md) | Security | Cryptography | 2 | Build a Python command-line tool at `/app/cracker.py` that reads one ciphertext file (path passed as the first argument) and writes the reco |
| [intrastat-meldung](tasks/intrastat-meldung/instruction.md) | Operations | Compliance | 3.0 | Run the month-end Intrastat close for the currently open period. Both directions, `outgoing_goods` and `incoming_goods`, need to be filed wi |
| [jax-speedrun-gpu](tasks/jax-speedrun-gpu/instruction.md) | ML | Training | 10 | Build a decoder-only causal transformer language model (100M–1B parameters) in JAX that trains from random initialization (no pretrained wei |
| [ks-solver-cpp](tasks/ks-solver-cpp/instruction.md) | Science | Physics | 10 | Solve the Kuramoto-Sivashinsky equation |
| [kv-live-surgery](tasks/kv-live-surgery/instruction.md) | Software | Systems | 4.0 | A key-value server is running on port 9000 and is under load from a separate load generator container. The server is intentionally slow. Mak |
| [lake-temp-glm](tasks/lake-temp-glm/instruction.md) | Science | Earth | 8.0 | Train a model to predict vertical lake water-temperature profiles for water-management use. The visible training observations are in `/app/d |
| [layout-config-recreation](tasks/layout-config-recreation/instruction.md) | Media | Design | 2 | `/app/data/layout.png` is the target poster. `/app/data/components/` contains the PNG asset library. |
| [layout-config-recreation2](tasks/layout-config-recreation2/instruction.md) | Media | Design | 2 | `/app/data/layout.png` is a graphic design assembled from image elements in `/app/data/components/`. |
| [legacy-utility-triage](tasks/legacy-utility-triage/instruction.md) | Operations | Claims | 3.5 | Resolve the electric-utility billing exception queue in `/app/packet/MODERN_CASES.json`. The local operating rules are in `/app/packet/OPERA |
| [live-database-cutover](tasks/live-database-cutover/instruction.md) | Software | Databases | 8.0 | We have an e-commerce app API server running locally at `http://main:8080`, currently backed by MySQL. We would like to migrate it to use Po |
| [math-eval-grader](tasks/math-eval-grader/instruction.md) | ML | Evaluation | 6 | `/paper/problems.jsonl` contains AIME integer-answer problems and mixed LaTeX-answer problems. |
| [medical-claims-processing](tasks/medical-claims-processing/instruction.md) | Operations | Claims | 2.0 | There are GOÄ medical invoices waiting in the workspace at `http://workspace:18073`. Process them as a claims reviewer would. |
| [mp-checkpoint-consolidation](tasks/mp-checkpoint-consolidation/instruction.md) | ML | Inference | 6.0 | A team trained a GPT-style MoE model using a modified Megatron-LM fork with 4-way Tensor Parallel, 2-way Pipeline Parallel, and 2-way Expert |
| [music-harmony](tasks/music-harmony/instruction.md) | Media | Music | 1.0 | You are provided a music excerpt in /app/Harmony.pdf. Complete the harmonization for four voices (SATB) in the style of a Bach chorale. Labe |
| [mvcc-lsm-compaction](tasks/mvcc-lsm-compaction/instruction.md) | Software | Databases | 4 | A storage-engine stress job found a data visibility failure during post-crash verification. The incident report is saved at `/app/crash_repo |
| [nextjs-performance](tasks/nextjs-performance/instruction.md) | Software | Frontend | 3.0 | Improve the performance and responsiveness of the warehouse web app in `/app`. |
| [ontology-kg-querying](tasks/ontology-kg-querying/instruction.md) | Software | Data engineering | 20 | The ArcRail coordination office publishes a shared OWL ontology for railway reporting, and member states submit RDF/Turtle extracts that are |
| [payments-pipeline-fix](tasks/payments-pipeline-fix/instruction.md) | Software | Systems | 2 | Speed up the worker startup for the financial transaction processing pipeline so overdraft notifications are correct, not missed or duplicat |
| [photonic-waveguide-routing](tasks/photonic-waveguide-routing/instruction.md) | Software | Algorithms | 0.75 | Route the photonic waveguides described in `/app/layout_spec.json` and write the waypoint result to `/app/routing_result_1.json`. Use the la |
| [pretrain-shard-corruption](tasks/pretrain-shard-corruption/instruction.md) | ML | Training | 2.0 | In `/app`, training completes successfully, but the validation loss is significantly higher than expected: |
| [production-planning](tasks/production-planning/instruction.md) | Operations | Supply chain | 4.0 | Use the documentation in `/app/data/README_DBGW.md` and the configuration in `/app/data/config/connections.yaml` together with the provided |
| [protein-autointerp-disulfide](tasks/protein-autointerp-disulfide/instruction.md) | Science | Biology | 2.0 | You are given 11 amino acid “training” sequences that make up a protein or part of a protein. For each sequence, you are given the 1-indexed |
| [react-lead-form](tasks/react-lead-form/instruction.md) | Software | Frontend | 5 | The React and TypeScript intake app in `/app` has a broken, shared submission workflow. Fix the form, validation, normalization, determinist |
| [retro-console-soc](tasks/retro-console-soc/instruction.md) | Hardware | RTL | 10 | Implement a retro 8-bit system-on-chip in synthesizable Verilog, placing your sources in `/app/src`. The architecture must be identical to t |
| [risk-scorer-replay](tasks/risk-scorer-replay/instruction.md) | ML | Evaluation | 4.0 | You are working in a model-risk migration workspace in `/app`. The command `/app/rebuild_parity_report.sh` should rebuild a legacy-scorer pa |
| [roy-polymorph-cn](tasks/roy-polymorph-cn/instruction.md) | Science | Chemistry | 3.0 | I'm working with twelve polymorphs of 5-methyl-2-((2-nitrophenyl)amino)thiophene-3-carbonitrile (ROY). For each conformer we have SCXRD geom |
| [rs-archive-clone](tasks/rs-archive-clone/instruction.md) | Software | Algorithms | 16 | Implement `/app/archive-clone`, a single-file script that behaves exactly the same as the provided reference binary `/app/artifacts/archive- |
| [satb-audio-transcription](tasks/satb-audio-transcription/instruction.md) | Media | Music | 8.0 | Transcribe the four-part SATB chorale in `/app/audio/task.mp3` into MusicXML and save it as `/app/score.musicxml`. |
| [session-window-debug](tasks/session-window-debug/instruction.md) | Software | Systems | 8 | A session window processor at `/app/app/` is not working correctly. The processor groups timestamped events into sessions based on an inacti |
| [sglang-qwen-burst](tasks/sglang-qwen-burst/instruction.md) | ML | Inference | 2.0 | After changing the local coding-agent runner to use the speculative decoding serving configuration from `/app/sglang`, it appears that some |
| [shadow-relay](tasks/shadow-relay/instruction.md) | Security | Forensics | 3 | Captured network data from a suspected exfiltration is at `/app/data/`. One internal host generated suspicious outbound activity and exchang |
| [sound-change-cascade](tasks/sound-change-cascade/instruction.md) | Science | Linguistics | 4 | An unknown proto-language underwent a cascade of ordered sound changes to produce a modern daughter language. Your task is to recover the co |
| [takens-embedding-lean](tasks/takens-embedding-lean/instruction.md) | Science | Math | 60 | Prove the theorem `takens_embedding_existential` in the Lean 4 project at `/task/`. |
| [telecom-entity-resolution](tasks/telecom-entity-resolution/instruction.md) | Software | Data engineering | 16 | Four CSV files at `/app/data/` represent independent billing systems from a regional telecom in Illinois (Mobile, Internet, Cable TV, Stream |
| [uefi-bootkit](tasks/uefi-bootkit/instruction.md) | Security | Forensics | 2 | The virtual machine in `/app/work/` shows unexpected startup behavior: a marker file appears during boot. Identify the mechanism and remove |
| [vba-userform-port](tasks/vba-userform-port/instruction.md) | Software | Frontend | 4.0 | Move the legacy Excel/VBA app in `/shared/legacy_app/` into a web app at `/workspace/generated_app/`. |
| [vf2-speedup-networkx](tasks/vf2-speedup-networkx/instruction.md) | Software | Algorithms | 4 | Build `fast_networkx`, a faster drop-in subset of NetworkX focused on VF2++ graph isomorphism. `import fast_networkx as fnx` must work from |
| [vllm-deepseek-streaming](tasks/vllm-deepseek-streaming/instruction.md) | ML | Inference | 2.0 | We recently migrated our agents to DeepSeek-R1 served via vllm. However, the clients occasionally get back corrupted streaming responses. So |
| [vpp-loss-divergence](tasks/vpp-loss-divergence/instruction.md) | ML | Training | 2 | The CPU training harness at `/app/pretrain.py` writes a deterministic loss trace to `/app/output/loss_trace.pt`, but the shipped installed f |
| [wal-recovery-ordering](tasks/wal-recovery-ordering/instruction.md) | Software | Databases | 6 | Repair the WAL-backed storage implementation under `/app/`. |
| [wdm-design](tasks/wdm-design/instruction.md) | Science | Physics | 4.0 | Design a 2D silicon-photonics device that demultiplexes the $1520\ \text{nm}$ and $1580\ \text{nm}$ wavelength bands into two distinct outpu |

## Sources

- Tasks from the harbor-framework/terminal-bench dataset (HuggingFace), v4.1.0, 66 tasks.
- Terminal-Bench is by Stanford + the Laude Institute (Merrill et al., May 2025). Leaderboard: tbench.ai.
- Each task ships with a Docker container, a natural-language instruction, and a programmatic success check. The agent gets a shell and iterates until the goal is reached or the turn budget runs out.
