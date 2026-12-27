# Independent Review Package: `BENCH-RAG-001` 40-Query Bilingual DEV/CAL Candidate Set

> **Status:** `CANDIDATE_PENDING_INDEPENDENT_REVIEW` — Preliminary AI-assisted proposals under Owner Protocol Decision `CHG-158` (CR-4). **Not** finalized ground truth, **not** `ExperimentProtocolFreeze`, and **not** formal benchmark evidence. `FINAL_TEST` remains sealed.

## 1. Protocol & Governance Binding
- **Change Record:** `09_change/CHG-158.yaml` (CR-4 Owner Protocol Decision by Asrın Dündar, 2026-12-27)
- **Independent Reviewer Required:** **Yavuz** (`WP-RAG-007` supporting reviewer / Item 63 independent acceptance gate)
- **CorpusVersion:** `cv_949e6a1b00017157be23d2123e26efac424d56bb1770c32b47c1ae679a2246c3` (75 chunks, `NASA-NTRS-19740010017`)
- **Live Qdrant Collection:** `rag-9ffc81ddb6a8892d45868a48`
- **Counts & Partitioning:** 40 queries total — `20 DEVELOPMENT` (`10 en`, `10 tr`) + `20 CALIBRATION` (`10 en`, `10 tr`), with **zero page/topic overlap** between DEV and CAL.

## 2. Independent Reviewer Sign-Off (Overall)
- **Reviewer:** Yavuz | **Overall Decision:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **UTC Date:** `__________`
- **Notes:** `____________________________________________________________________`

---

## 3. Candidate Queries (40)

### `q-dev-en-01` (DEVELOPMENT · `en` · p.24)
- **Query:** How does the penetration coefficient influence machining stability in the Type A chatter model?
- **Proposed `relevant_chunk_ids`:** `kc_dedee397701a5602a005f9467e6ca511c7ff265a26991e292beecb48ef93c6ff`
- **Rationale:** Defines Type A chatter stability criteria: maximize K* and A, minimize k1.
- **Supporting Excerpts:** `p.24`: Type A chatter, K* as the penetration coefficient, and X as a stiffness term for the machine tool structure. He concludes that k1 should be as small as possible, while A and K* should be as large as possible for maximum stability. The dynam...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-en-02` (DEVELOPMENT · `en` · p.42, p.43, p.44, p.45)
- **Query:** How does increasing tool flank land width affect dynamic thrust pressure in the reported brass cutting experiments?
- **Proposed `relevant_chunk_ids`:** `kc_58641b473ce7196a1e36f407e93e07bcd565d47668f139862fb476e519d9b403`, `kc_63afe661b79e88268238d4a983ed75aba0c77e9546db445d1f407c70851710ea`, `kc_65c19b0abc3f8fc42000488a288b437dd925d5535b599a3b5ad97b83c3ae606b`, `kc_a5ac0a14698bdd3a2b4e80c8d632d098fd6163e7b070f53024ad09b90d0654a1`
- **Rationale:** Brass flank-land tests (0.02, 0.125, 0.250 mm) showing higher dynamic thrust pressure and 90-deg phase shift.
- **Supporting Excerpts:** `p.42`: The effect of a flank land (1) on the dynamic cutting pressure in the thrust direction is shown in Figure 14 where results using a sharp tool and tools with 0. 125mm (5 x 10 - 3 in.) and 0.250mm (10 x 10 - 3 in.) flank lands are used. 1050 ... | `p.43`: z 1 = 0.250 mm eL = 0.125 mm 2800 0 ~ = 0.02 mm (SHARP) MATERIAL - BRASS cr ZO C 4 v 1400 - a 0 40 80 1600 INVERSE OF WAVELENGTH 1-A(m 1) 1800 OO 1350 Ut 900 450 0 40 80 160 INVERSE OF WAVELENGTH 1/ (m-1) Figure 14. The effect of flank land... | `p.44`: The resuls show that adding a flank land increases the dynamic cutting pressure considerably - the larger the land, the larger the increase. The phase between the dynamic cutting pressure and tool motion (0t) can be seen to approach 90 deg ... | `p.45`: 7 X 109 -- z LU v 0.25 mm 0 1.- 0.14 mm I- A = 0.125 mm O = 0.02 mm (SHARP) MAT. - BRASS _ _ I THEORYS4i wwX, -R ( )2 2, k t 2 2 X Ox7 kq =119 X 106 N/m2 k = 0.92 X 1015 N/m 3 - deg. I- z 7.X 10 2.5 X 10-' 2.5 X 10-6 2.5 X 10' 1 2, (m) Figu...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-en-03` (DEVELOPMENT · `en` · p.55)
- **Query:** How does flank wear land evolve over cutting time and why is a fixed 0.125 mm tool-life threshold ambiguous?
- **Proposed `relevant_chunk_ids`:** `kc_5143e033a31c7bbad59b79a54d5023a4309f66e73c95fd89e6d3854cbcaf4ef4`
- **Rationale:** Figure 22 shows initial rapid wear followed by steady wear rate; discusses 0.125 mm vs 0.5–1.0 mm criteria.
- **Supporting Excerpts:** `p.55`: A typical flank wear land versus time result is shown in Figure 22. It can be seen that after an initial high rate of wear, the wear rate stabilizes and becomes constant. The arbitrary tool life measured at a flank land of 0. 125mm (5 x 10 ...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-en-04` (DEVELOPMENT · `en` · p.13, p.14, p.15)
- **Query:** Which machine-tool and cutting-process parameters govern chatter and tool wear in the NASA investigation scope?
- **Proposed `relevant_chunk_ids`:** `kc_089bd1a5d6935776e7feff1d380d96b773eaea7558c6b1a85e2f18ce0633f64b`, `kc_629f5ab3ce33817c463c4847a3208b9c9c34c10a730cb14559b6eb6a5d32e53b`, `kc_f53125527d1caf621cdb164458a7569f8352ab697658c69e749a9e6aca31f7b6`
- **Rationale:** Lists machine-tool structural factors, machining variables, and static/dynamic/tool-wear study objectives.
- **Supporting Excerpts:** `p.13`: TECHNICAL MEMORADUM X-64830 AN INVESTIGATION OF CHATTER AND TOOL WEAR WHEN MACHINING TITANIUM SECTION I. INTRODUCTION The increase in use of titanium in the aerospace industry is one example of a trend in the industry towards the use of new... | `p.14`: (i) Machine Tool - mass, stiffness, damping, natural frequencies, and orientation of principal axes of vibration. (ii) Machining - speed, feed, depth-of-cut*, width-of-cut, type of machining process (i.e., milling, turning, etc.), and numbe... | `p.15`: It is proposed, therefore, in this report to examine: (a) Static cutting - to study the effect of the tool variables on machining forces, to minimize machining forces and reduce machining tolerances. (b) Dynamic cutting - to examine the var...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-en-05` (DEVELOPMENT · `en` · p.17, p.19, p.20)
- **Query:** How are shear-plane forces and normal stress computed from measured cutting and thrust forces in Merchant's model?
- **Proposed `relevant_chunk_ids`:** `kc_1a1cfc124a2ebd8749dec0b0985d3ad5705eb72ae6bb776387bd1a1e3dc95007`, `kc_78454161e387b141d8896bac0e104d459b5f98a1d56371ea79ea4b0957546be9`, `kc_cc5921f224efe1dd7030b0809ae0bf5bbeb574a977f1fd0f80ab8b5aacef529e`
- **Rationale:** Presents thin shear-plane approximation, force resolution equations (4)-(5), and stress equations (8)-(9).
- **Supporting Excerpts:** `p.17`: Merchant's model is still used widely today, with a few modifications. It has now been established that the shear plane may be a shear zone or wedge with a finite width [7,81, but the thin shear plane is still considered a good approximatio... | `p.19`: If the forces in the cutting and thrust directions and the shear angle are known, then the forces acting on the shear plane can be calculated as F = F cos - Ft sin 0 (4) and F = F sin 0 + F cos . (5) Now if Fe and Ft are plotted against chi... | `p.20`: 1 s s w Al (8)S and 1 NSAF SN - (9)N w Al S Alternatively, if these variables are found to vary with undeformed chip thickness, then the nose force (P) can be found by letting Q tend to zero in equation (1). With the components of P and Pt ...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-en-06` (DEVELOPMENT · `en` · p.22, p.23)
- **Query:** At what oscillation amplitude relative to flank clearance angle does rigid tool-workpiece contact occur?
- **Proposed `relevant_chunk_ids`:** `kc_7e51578591d976db575f7a7643692ab57129e5a63a2d89d74858edf8bda0e2b2`, `kc_f079fd96a50f8853d4e3ba748dc559526875452103b13124d5b0abe589421f88`
- **Rationale:** Defines oscillating flank force Pt and rigid contact threshold theta > gamma_m in equations (15)-(22).
- **Supporting Excerpts:** `p.22`: 6 2X cos (2rx/A) (15) The component of oscillating flank force in the thrust direction (Pt) can be considered as being a function of the extent of deformation ( 6 /7), so that Pt = kt w. cos , (16)2irX 2rx where kt is a coefficient dependen... | `p.23`: Now if 6 > y m , then rigid contact takes place between the tool and the workpiece and the above equations may not be valid. Tool/workpiece contact will occur when 6max- Ym (20) Substituting the maximum value of 6 from equation (15) gives 1...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-en-07` (DEVELOPMENT · `en` · p.26, p.27, p.28)
- **Query:** How were static and dynamic stiffness supplied to the cutting tool during sinusoidal oscillation tests?
- **Proposed `relevant_chunk_ids`:** `kc_2b87e30ecf289cbcbd4c9a8180e965bd4c88ed64deffbaa56c92f9f0985f72fa`, `kc_52bd78ef912774353512e6e235d6b6d40d796523d4f3d3b68ae4dc91d40dd98a`, `kc_d25aaa8679c347557952acf4d4ac623a691430e1a4f55b0def66920df0c0d6a7`
- **Rationale:** Describes AC/DC electromagnetic tool control system, dynamometer, and sinusoidal test procedure.
- **Supporting Excerpts:** `p.26`: system as well as an ac control system were developed so that both static and dynamic stiffness was supplied to the tool. Both the force dynamometer and tool control system are described in more detail in an earlier report by the author [16... | `p.27`: CONTROL SIGELECTROMAGNETICNAL FORCEORKPIECEDYNAMOMETER FORCEVISICORDER OSCILLOCOPE PHASE METER VOLTMETER PHASEMETER SLIDEWAY DISPLACEMENT BRIDGE XF, F CIRCUITS BRI LA PLAYBACK CHECKS DETECTION TAPE RECORDER X, Fc, F RECORD Figure 4. Monitor... | `p.28`: The tool control system was then set for either a sinusoidally oscillating or a stationary tool. If the tool was expected to oscillate, then the frequency and amplitude would be set at this stage. The tape recorder would then be placed in a...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-en-08` (DEVELOPMENT · `en` · p.29, p.30)
- **Query:** What happens to static cutting and thrust forces in free-machining brass as undeformed chip thickness and rake angle change?
- **Proposed `relevant_chunk_ids`:** `kc_2c72109613512df9823a1413687646cb47e251b926b46b473e670befed323590`, `kc_345676c414acfd1b247d42b1b3787ad12592f43549089938d38a2ab631f8c2c7`
- **Rationale:** Reports static brass tests across three rake angles showing linear force variation with chip thickness.
- **Supporting Excerpts:** `p.29`: 2. Static Tests (Free Machining Material). The variation of machining forces in the cutting and thrust directions with undeformed chip thickness is shown in Figure 5 for three different values of tool rake angle (a). In all three cases, the... | `p.30`: 1350 1350 900 900 Mat. = Brass w 6. 2 5 mm N = 64 r.p.m. 32 " - THRUST UNDEFORMED CHIP THICKNESS - t I (mm) UNDEFORMED CHIP THICKNESS -t I (mm) a) RAKE ANGLE (a) = 00 b) RAKE ANGLE a = 10 _=00 w6.5m 1350 2 27 = 10 o 31 900 0 LU y MAT = BRAS...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-en-09` (DEVELOPMENT · `en` · p.58)
- **Query:** How much does tool lapping reduce nose force per unit width across 0, 10, and 20 degree rake angles?
- **Proposed `relevant_chunk_ids`:** `kc_c01b8ff29bec25b9f89dfe8dae9c7d2bf20874a72642a580db358951958a5a75`
- **Rationale:** Table 4 quantifies nose force/unit width drop from 7.8/5.9/4.7 (ground) to 2.0/2.6/2.9 (lapped).
- **Supporting Excerpts:** `p.58`: TABLE 4. THE EFFECT ON NOSE FORCE OF LAPPING THE TOOL Rake Angle Nose Force/Unit Width* (af) Conventionally Ground Lapped 00 7.8 2.0 100 5.9 2.6 200 4.7 2.9 *All ratios are based on nose forces machining brass with a conventional ground too...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-en-10` (DEVELOPMENT · `en` · p.54, p.65)
- **Query:** Why do electrolytic spark-out grinding and lapping extend tool life in the initial wear regime?
- **Proposed `relevant_chunk_ids`:** `kc_2aeea033673d61760f54c1a5402a9648ed26e98e25b4fede2ebef9780a14c5e2`, `kc_3990e122bdd3eba88542eb8364024f4ef67477b5db791e0f29622284b733a8f5`
- **Rationale:** Explains cool grind + zero-feed spark-out edge finish (p. 54) and 30% tool-life gain from reduced initial wear (p. 65).
- **Supporting Excerpts:** `p.54`: They found that letting the wheel spark-out with a zero feed condition inproved the tool surface and cutting edge finish and they concluded that this along with the "cool grind" obtained with electrolytics was one major reason why tool life... | `p.65`: The increased tool life us not quite so marked and is partly a function of reduced initial tool wear. However, a 30 percent increase in tool life is certainly beneficial, as the lapping principle described earlier will add very little to th...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-tr-01` (DEVELOPMENT · `tr` · p.24)
- **Query:** Tip A tırlama (chatter) modelinde nüfuziyet katsayısı K* ve yapısal rijitlik işleme kararlılığını nasıl etkiler?
- **Proposed `relevant_chunk_ids`:** `kc_dedee397701a5602a005f9467e6ca511c7ff265a26991e292beecb48ef93c6ff`
- **Rationale:** Cross-lingual causal query targeting Type A chatter stability criteria (maximize K* and A, minimize k1) on p. 24.
- **Supporting Excerpts:** `p.24`: Type A chatter, K* as the penetration coefficient, and X as a stiffness term for the machine tool structure. He concludes that k1 should be as small as possible, while A and K* should be as large as possible for maximum stability. The dynam...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-tr-02` (DEVELOPMENT · `tr` · p.42, p.43, p.44, p.45)
- **Query:** Pirinç kesme deneylerinde yanak aşınma şeridi (flank land) genişliği arttıkça dinamik itme basıncı nasıl değişir?
- **Proposed `relevant_chunk_ids`:** `kc_58641b473ce7196a1e36f407e93e07bcd565d47668f139862fb476e519d9b403`, `kc_63afe661b79e88268238d4a983ed75aba0c77e9546db445d1f407c70851710ea`, `kc_65c19b0abc3f8fc42000488a288b437dd925d5535b599a3b5ad97b83c3ae606b`, `kc_a5ac0a14698bdd3a2b4e80c8d632d098fd6163e7b070f53024ad09b90d0654a1`
- **Rationale:** Cross-lingual query on brass dynamic thrust pressure across 0.02–0.250 mm flank lands (pp. 42–45).
- **Supporting Excerpts:** `p.42`: The effect of a flank land (1) on the dynamic cutting pressure in the thrust direction is shown in Figure 14 where results using a sharp tool and tools with 0. 125mm (5 x 10 - 3 in.) and 0.250mm (10 x 10 - 3 in.) flank lands are used. 1050 ... | `p.43`: z 1 = 0.250 mm eL = 0.125 mm 2800 0 ~ = 0.02 mm (SHARP) MATERIAL - BRASS cr ZO C 4 v 1400 - a 0 40 80 1600 INVERSE OF WAVELENGTH 1-A(m 1) 1800 OO 1350 Ut 900 450 0 40 80 160 INVERSE OF WAVELENGTH 1/ (m-1) Figure 14. The effect of flank land... | `p.44`: The resuls show that adding a flank land increases the dynamic cutting pressure considerably - the larger the land, the larger the increase. The phase between the dynamic cutting pressure and tool motion (0t) can be seen to approach 90 deg ... | `p.45`: 7 X 109 -- z LU v 0.25 mm 0 1.- 0.14 mm I- A = 0.125 mm O = 0.02 mm (SHARP) MAT. - BRASS _ _ I THEORYS4i wwX, -R ( )2 2, k t 2 2 X Ox7 kq =119 X 106 N/m2 k = 0.92 X 1015 N/m 3 - deg. I- z 7.X 10 2.5 X 10-' 2.5 X 10-6 2.5 X 10' 1 2, (m) Figu...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-tr-03` (DEVELOPMENT · `tr` · p.55)
- **Query:** Kesme süresine bağlı yanak aşınması eğrisinde başlangıç aşınma hızı neden sabitlenir ve 0.125 mm sınırı neden belirsizdir?
- **Proposed `relevant_chunk_ids`:** `kc_5143e033a31c7bbad59b79a54d5023a4309f66e73c95fd89e6d3854cbcaf4ef4`
- **Rationale:** Cross-lingual diagnostic query on Figure 22 wear-rate stabilization and 0.125 mm tool-life ambiguity (p. 55).
- **Supporting Excerpts:** `p.55`: A typical flank wear land versus time result is shown in Figure 22. It can be seen that after an initial high rate of wear, the wear rate stabilizes and becomes constant. The arbitrary tool life measured at a flank land of 0. 125mm (5 x 10 ...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-tr-04` (DEVELOPMENT · `tr` · p.13, p.14, p.15)
- **Query:** NASA çalışmasında takım tezgahı titreşimleri ve kesme parametreleri açısından hangi değişkenler incelenmektedir?
- **Proposed `relevant_chunk_ids`:** `kc_089bd1a5d6935776e7feff1d380d96b773eaea7558c6b1a85e2f18ce0633f64b`, `kc_629f5ab3ce33817c463c4847a3208b9c9c34c10a730cb14559b6eb6a5d32e53b`, `kc_f53125527d1caf621cdb164458a7569f8352ab697658c69e749a9e6aca31f7b6`
- **Rationale:** Cross-lingual scope query covering machine-tool stiffness/damping and cutting-process variables (pp. 13–15).
- **Supporting Excerpts:** `p.13`: TECHNICAL MEMORADUM X-64830 AN INVESTIGATION OF CHATTER AND TOOL WEAR WHEN MACHINING TITANIUM SECTION I. INTRODUCTION The increase in use of titanium in the aerospace industry is one example of a trend in the industry towards the use of new... | `p.14`: (i) Machine Tool - mass, stiffness, damping, natural frequencies, and orientation of principal axes of vibration. (ii) Machining - speed, feed, depth-of-cut*, width-of-cut, type of machining process (i.e., milling, turning, etc.), and numbe... | `p.15`: It is proposed, therefore, in this report to examine: (a) Static cutting - to study the effect of the tool variables on machining forces, to minimize machining forces and reduce machining tolerances. (b) Dynamic cutting - to examine the var...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-tr-05` (DEVELOPMENT · `tr` · p.17, p.19, p.20)
- **Query:** Merchant kesme düzlemi modelinde kesme ve itme kuvvetlerinden kayma düzlemi gerilmeleri nasıl hesaplanır?
- **Proposed `relevant_chunk_ids`:** `kc_1a1cfc124a2ebd8749dec0b0985d3ad5705eb72ae6bb776387bd1a1e3dc95007`, `kc_78454161e387b141d8896bac0e104d459b5f98a1d56371ea79ea4b0957546be9`, `kc_cc5921f224efe1dd7030b0809ae0bf5bbeb574a977f1fd0f80ab8b5aacef529e`
- **Rationale:** Cross-lingual query on shear-plane force projection and stress equations (pp. 17, 19, 20).
- **Supporting Excerpts:** `p.17`: Merchant's model is still used widely today, with a few modifications. It has now been established that the shear plane may be a shear zone or wedge with a finite width [7,81, but the thin shear plane is still considered a good approximatio... | `p.19`: If the forces in the cutting and thrust directions and the shear angle are known, then the forces acting on the shear plane can be calculated as F = F cos - Ft sin 0 (4) and F = F sin 0 + F cos . (5) Now if Fe and Ft are plotted against chi... | `p.20`: 1 s s w Al (8)S and 1 NSAF SN - (9)N w Al S Alternatively, if these variables are found to vary with undeformed chip thickness, then the nose force (P) can be found by letting Q tend to zero in equation (1). With the components of P and Pt ...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-tr-06` (DEVELOPMENT · `tr` · p.22, p.23)
- **Query:** Salınımlı kesmede takım ile iş parçası arasında rijit temas hangi açı koşulunda başlar?
- **Proposed `relevant_chunk_ids`:** `kc_7e51578591d976db575f7a7643692ab57129e5a63a2d89d74858edf8bda0e2b2`, `kc_f079fd96a50f8853d4e3ba748dc559526875452103b13124d5b0abe589421f88`
- **Rationale:** Cross-lingual query on rigid tool/workpiece contact condition theta > gamma_m (pp. 22–23).
- **Supporting Excerpts:** `p.22`: 6 2X cos (2rx/A) (15) The component of oscillating flank force in the thrust direction (Pt) can be considered as being a function of the extent of deformation ( 6 /7), so that Pt = kt w. cos , (16)2irX 2rx where kt is a coefficient dependen... | `p.23`: Now if 6 > y m , then rigid contact takes place between the tool and the workpiece and the above equations may not be valid. Tool/workpiece contact will occur when 6max- Ym (20) Substituting the maximum value of 6 from equation (15) gives 1...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-tr-07` (DEVELOPMENT · `tr` · p.26, p.27, p.28)
- **Query:** Sinüzoidal takım salınım testlerinde statik ve dinamik rijitlik elektromanyetik kontrol sistemiyle nasıl sağlanmıştır?
- **Proposed `relevant_chunk_ids`:** `kc_2b87e30ecf289cbcbd4c9a8180e965bd4c88ed64deffbaa56c92f9f0985f72fa`, `kc_52bd78ef912774353512e6e235d6b6d40d796523d4f3d3b68ae4dc91d40dd98a`, `kc_d25aaa8679c347557952acf4d4ac623a691430e1a4f55b0def66920df0c0d6a7`
- **Rationale:** Cross-lingual experimental setup query for AC/DC tool control and dynamometer instrumentation (pp. 26–28).
- **Supporting Excerpts:** `p.26`: system as well as an ac control system were developed so that both static and dynamic stiffness was supplied to the tool. Both the force dynamometer and tool control system are described in more detail in an earlier report by the author [16... | `p.27`: CONTROL SIGELECTROMAGNETICNAL FORCEORKPIECEDYNAMOMETER FORCEVISICORDER OSCILLOCOPE PHASE METER VOLTMETER PHASEMETER SLIDEWAY DISPLACEMENT BRIDGE XF, F CIRCUITS BRI LA PLAYBACK CHECKS DETECTION TAPE RECORDER X, Fc, F RECORD Figure 4. Monitor... | `p.28`: The tool control system was then set for either a sinusoidally oscillating or a stationary tool. If the tool was expected to oscillate, then the frequency and amplitude would be set at this stage. The tape recorder would then be placed in a...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-tr-08` (DEVELOPMENT · `tr` · p.29, p.30)
- **Query:** Serbest işlenen pirinçte talaş kalınlığı ve talaş açısı (rake angle) statik kesme kuvvetlerini nasıl değiştirir?
- **Proposed `relevant_chunk_ids`:** `kc_2c72109613512df9823a1413687646cb47e251b926b46b473e670befed323590`, `kc_345676c414acfd1b247d42b1b3787ad12592f43549089938d38a2ab631f8c2c7`
- **Rationale:** Cross-lingual query on static brass cutting/thrust force trends with chip thickness and rake angle (pp. 29–30).
- **Supporting Excerpts:** `p.29`: 2. Static Tests (Free Machining Material). The variation of machining forces in the cutting and thrust directions with undeformed chip thickness is shown in Figure 5 for three different values of tool rake angle (a). In all three cases, the... | `p.30`: 1350 1350 900 900 Mat. = Brass w 6. 2 5 mm N = 64 r.p.m. 32 " - THRUST UNDEFORMED CHIP THICKNESS - t I (mm) UNDEFORMED CHIP THICKNESS -t I (mm) a) RAKE ANGLE (a) = 00 b) RAKE ANGLE a = 10 _=00 w6.5m 1350 2 27 = 10 o 31 900 0 LU y MAT = BRAS...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-tr-09` (DEVELOPMENT · `tr` · p.58)
- **Query:** Takım lepleme (lapping) işlemi 0, 10 ve 20 derece talaş açılarında burun kuvvetini (nose force) ne kadar azaltır?
- **Proposed `relevant_chunk_ids`:** `kc_c01b8ff29bec25b9f89dfe8dae9c7d2bf20874a72642a580db358951958a5a75`
- **Rationale:** Cross-lingual numerical comparison query targeting Table 4 nose force ratios (p. 58).
- **Supporting Excerpts:** `p.58`: TABLE 4. THE EFFECT ON NOSE FORCE OF LAPPING THE TOOL Rake Angle Nose Force/Unit Width* (af) Conventionally Ground Lapped 00 7.8 2.0 100 5.9 2.6 200 4.7 2.9 *All ratios are based on nose forces machining brass with a conventional ground too...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-dev-tr-10` (DEVELOPMENT · `tr` · p.54, p.65)
- **Query:** Elektrolitik taşlamada sıfır ilerlemeli kıvılcım bitirme (spark-out) takım ömrünü başlangıç aşınmasını azaltarak nasıl uzatır?
- **Proposed `relevant_chunk_ids`:** `kc_2aeea033673d61760f54c1a5402a9648ed26e98e25b4fede2ebef9780a14c5e2`, `kc_3990e122bdd3eba88542eb8364024f4ef67477b5db791e0f29622284b733a8f5`
- **Rationale:** Cross-lingual causal query on electrolytic spark-out grinding and 30% initial-wear tool-life improvement (pp. 54, 65).
- **Supporting Excerpts:** `p.54`: They found that letting the wheel spark-out with a zero feed condition inproved the tool surface and cutting edge finish and they concluded that this along with the "cool grind" obtained with electrolytics was one major reason why tool life... | `p.65`: The increased tool life us not quite so marked and is partly a function of reduced initial tool wear. However, a 30 percent increase in tool life is certainly beneficial, as the lapping principle described earlier will add very little to th...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-en-01` (CALIBRATION · `en` · p.35)
- **Query:** How does the shear-plane shear stress of titanium compare with brass in the reported machining tests?
- **Proposed `relevant_chunk_ids`:** `kc_1d182c409c7b80f1751349cf5a6ab653c8f190a916fc1e2dc46c13f7ccb546e7`
- **Rationale:** Table 2 shows titanium/brass shear stress ratio ~2 vs normal/nose stress ratio ~5–6.
- **Supporting Excerpts:** `p.35`: Table 2 is a summary of the shear plane results previously shown and shows that the ratio of shear stress for the two materials is only about two, whereas the ratio of compressive or normal stresses and nose forces for the same materials is...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-en-02` (CALIBRATION · `en` · p.51, p.52, p.53)
- **Query:** Why did the 1974 NASA study identify limitations of titanium-carbide tool coatings when machining titanium?
- **Proposed `relevant_chunk_ids`:** `kc_65fe970500713abfb51800fff7f921cbe0f8bfd2b84ec615851d7df4df36c63d`, `kc_8b2cb07dae60e1508a8a1a0b50392e918afac41660cd15f807d7389cd080dd88`, `kc_958874e86b4c7d16b7f9ee3ca0dc3fdd2a47effbccb458bebc2375b25db26af1`
- **Rationale:** Explains high tip temperatures, low thermal conductivity, oxide/ceramic reactivity, and lack of non-reactive lubricating coating.
- **Supporting Excerpts:** `p.51`: G. The Effect of New Tool Materials and Surface Treatments on the Machining of Titanium Review. The high cutting temperatures, when machining titanium, are associated with the unusually high shear angles and hence high chip velocities, toge... | `p.52`: Suh [24] has shown that oxide treatment of tungsten carbide tools can increase tool life by up to 80 percent. So far he has had success using titanium dioxide, zirconium oxide, aluminum oxide, chromium sesquioxide, and tantalum oxide. Howev... | `p.53`: Titanium, therefore, is difficult to machine due to the lack of a suitable tool material to machine it with. Hopefully, a tool coating or material can be developed that will produce a suitable lubricating film that will protect the tungsten...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-en-03` (CALIBRATION · `en` · p.25, p.69)
- **Query:** How do cutting speed, flank clearance angle and flank land width influence the stabilizing force during machining?
- **Proposed `relevant_chunk_ids`:** `kc_369c673a5531a283685d372958243783895b9b439da673f9f7b15dbcc2609198`, `kc_6a124023103456ffbdb82657306165724f1ad6853d7ff88b527f9903bd862a01`
- **Rationale:** Page 69 states inverse proportionality to speed and clearance angle and quadratic scaling with flank land; p. 25 gives quadrature force Pt.
- **Supporting Excerpts:** `p.25`: amplitude of the quadrature component of thrust force in equation (16) for a given width-of-cut, w, and vibration amplitude, X, is still dependent on 1/ mX. A plot of R t/wX and 0t against 1/A or 1/y m should show that the dynamic cutting p... | `p.69`: The dynamic cutting tests demonstrate that the dynamic cutting force in the thrust direction due to flank contact is a quadrature stabilizing force, inversely proportional to the cutting speed, inversely proportional to flank clearance angl...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-en-04` (CALIBRATION · `en` · p.36)
- **Query:** How do normal compressive stresses measured in machining tests compare with static compression tests for titanium and brass?
- **Proposed `relevant_chunk_ids`:** `kc_6514722ff313dfacc5cb2dc268a3af96fa3ff721f34085a064d3a55899c2c644`
- **Rationale:** Table 3 directly compares machining normal compressive stress and nose force against static compression stress.
- **Supporting Excerpts:** `p.36`: TABLE 3. COMPARING THE MATERIAL PROPERTIES OBTAINED FROM MACHINING TESTS WITH THOSE FROM STATIC COMPRESSION TESTS Material Normal or Nose Force Static Compressive Per Unit Compressive Stress (N/m 2 ) Width (N/m) Stress+ (N/m 2) Brass 1.1 to...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-en-05` (CALIBRATION · `en` · p.31, p.32)
- **Query:** How do static cutting forces and nose forces behave when machining titanium at 16 rpm across different rake angles?
- **Proposed `relevant_chunk_ids`:** `kc_3258479248e72227fd17b441bf97d1601dfd4925c1d1c64dc2f5aaebbd1e8c2f`, `kc_87848761249d13bc5e59d49009a00f5f472bc30f859edf4a3a892015b7e6e839`
- **Rationale:** Reports static titanium force and nose-force measurements at w=1.88 mm, N=16 rpm across rake angles 0–30 deg.
- **Supporting Excerpts:** `p.31`: 117 81 NOSE FORCE 162 122 NOSE FORCE 675 675 / MAT. = TITANIUM .4 450 ( 1 1.88mm N 16 r.p.m U IT: TITANIUM 225~ S225 w =1.88.. N = 16 r.p.m. 0 - 0 0 0.125 0.750 0 0.125 0.250 0.375 UNDEFORMED CHIP THICKNESS - t I (mm) UNDEFORMED CHIP THICKN... | `p.32`: a = 00 a = 120 a = 200 a = 300 117 81 50 32 / 162 122 101 146 080 135 o 0 Z MAT.: TITANIUM 45 w = 1.88 mm N = 16 r.p.m. 0 0 100 200 300 RAKE ANGLE (a) - DEGREES Figure 7. The variation of tool nose force with rake angle when machining titan...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-en-06` (CALIBRATION · `en` · p.46, p.47, p.48, p.49, p.50)
- **Query:** How do rake angle and flank land affect dynamic cutting pressure and tool/workpiece contact when machining titanium?
- **Proposed `relevant_chunk_ids`:** `kc_235b3350b4c7e53888cb459af5cfa70c1671b7cc4b2527cf4edc0eb67a07a265`, `kc_3ff61dfb803bfc87781c84aa2985f20ed6a4d6b8f7bebaea44fd85f06a82e40b`, `kc_490b3ee4ced8b50a55aec71c9b5e6f0d6610621a6baaafce89d9a699e15f1c34`, `kc_83d714d3b46b0b60e56580a7faa0a36de265f1fd70b3ed47c109ab57f18a7f7e`, `kc_d57201c206dd2acb9a88fd92d40a6ce2d64ed047484f51967904887c0b41e7ad`
- **Rationale:** Reports titanium dynamic thrust pressure, phase theta_t, contact points, and theoretical kq=98e6 N/m^2 fits.
- **Supporting Excerpts:** `p.46`: 4200 2800 Z 1400 0 UJ 0 I- 0o. INVEE OF WAVELENGTH 1A(m 1 ) I ~ kq- O - LN2 ) r00 1m6 2 17.00MATERIAL - TITANIUMTHEORY INVERSE OF WAVELENGTH 1/7Nd. 1 400 -0 40 SINVRS OF WAVELENGTH 1 N in the thrust direction - titanium. C34 | `p.47`: 1800 1 / Tm = 7.00 f Tm = 17.00 SOLID POINTS - TOOL/WORKPIECE CONTACT 1350 THEORY Ot = ten-1 F 2rnkt I LYmkq J Skq = 98 X 106 N/m 2 kt = 1.2 X 106 N/m- deg. et 900 I 450 I TOOL/WORKPIECE CONTACT 0 0 160 320 480 INVERSE OF WAVELENGTH 1/yX Fi... | `p.48`: z MAT: TITANIUM 00 a100 Ym.5800 = 15.a° [O a = 20 Y am= 17.00 - 28002800 a = 30' Ym = 15.90 kq = 0-224 X 106 N/n 2 - due to rake angle variation k t= 1.2 X 106 N/m - dee. - I 5 I- " N 1400 I- U I 0 > CONTACTz TOOL/WORKI ECE 0 0 800 1600 240... | `p.49`: O = 0.19 mm . = 0.11 mm S= 0.022mm(SHARP) MAT.- TITANIUM 2800 I- (O w X cc z14002u C. Z 0 40 O 01-0 0 40 80 120 INVERSE OF WAVELENGTH 1/A (m-1) Figure 19. Effect of flank land (1) on dynamic cutting pressure in thrust direction - titanium. ... | `p.50`: 42 X 108 oI I / CI-- - 7 X 108 SMAT.-TITANIUM THEORY O = 0.19 mm Rt 2kt 2 \ 2 = 0.11mm wX q2 O = 0.022 mn kq = 98 X 106 N/M2 7X10 7 7 X 10 7 kt' = 2.2 X 1015 N/M 3 - deg. 7.5 X 10" k 2.5 X 10 2.5 X 10-6 2.5 X 10.5 e 2/X (m) Figure 20. The v...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-en-07` (CALIBRATION · `en` · p.60)
- **Query:** How do TiC-coated tool nose forces compare with conventionally ground and lapped tools on titanium versus brass?
- **Proposed `relevant_chunk_ids`:** `kc_08bf3e6514bf7ee36709071becee4d7d1b0aad293bfe3e03a6f5207d47d7da06`
- **Rationale:** Table 5 lists thrust and cutting nose forces for TiC-coated, conventionally ground, and lapped tools.
- **Supporting Excerpts:** `p.60`: TABLE 5. TOOL NOSE FORCES FOR A TiC COATED TOOL COMPARED TO CONVENTIONALLY GROUND OR LAPPED TOOLS Machining Machining Titanium Brass Conventionally Lapped TiC Coated Ground Tool Tool Tool Thrust Force (N) 27 162 50 122 C uttingForce (N) 81 ...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-en-08` (CALIBRATION · `en` · p.67, p.68)
- **Query:** Which coolant delivery method best reduces tool temperature and delays C2 carbide tool breakdown when machining titanium?
- **Proposed `relevant_chunk_ids`:** `kc_106ed677e79740a688356914234abd4b7ffad67b736be2d53f79bc6e3a3d4416`, `kc_367ec9cdae68320ee2e6b498b3165ae52d14dceb370bc2b4ffb3c7d3cc675ecd`
- **Rationale:** Compares spray mist (30/100 psi), flood coolant, through-the-tool coolant, air-only, and no coolant on C2 carbide.
- **Supporting Excerpts:** `p.67`: 100 O SPRAY MIST - 100 psi A FLOOD COOLANT V SPRAY MIST - 30 psi ]O AIR ONLY - 100 psi 80 X THROUGH -THE-TOOL COOLANT LU S TEMPERATURE PROFILE ABOVE SAMBIENT WHEN MACHINING LU WITH NO COOLANT MAT. TITANIUM 60 -TOOL. H. S. S. S0 s = 13.2 m/m... | `p.68`: I TOOL BREAKDOWN 0.125 -0.125 O FLOOD COOLANT a &A SPRAY MIST SV NO COOLANT AO O MAT: TITANIUM AO = 55 m/minS TOOL: C2 CARBIDE 9 = 0.125 mm/rev. Z w = 1.25 mm U. 0 I I 0 60 120 TIME (mins) Figure 30. Flank wear land against time curves, wit...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-en-09` (CALIBRATION · `en` · p.66)
- **Query:** What HSS tool geometry angles were specified for the coolant effectiveness comparison tests?
- **Proposed `relevant_chunk_ids`:** `kc_b20650cad72de3ece4e12c422a6cab2c360aa7267a688f93b5ae25b19c211713`
- **Rationale:** Lists exact HSS side/back rake (10 deg), end/side relief (3 deg), clearance (8 deg), and cutting edge angles.
- **Supporting Excerpts:** `p.66`: H. S. S. Tooling was used for these tests with the following tool geometry: Side rake = 10 deg Back rake = 10 deg End relief = 3 deg End clearance = 8 deg Side relief = 3 deg Side Clearance = 8 deg Side cutting edge = 3 deg End cutting edge...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-en-10` (CALIBRATION · `en` · p.70, p.71)
- **Query:** Why has titanium usage grown in aerospace airframes compared with earlier aircraft such as the Boeing 707?
- **Proposed `relevant_chunk_ids`:** `kc_9c43a34bd5c87ec83cfacce4c217c6de06db976197661c4aceebd5cfc00a7a17`, `kc_b8983f39395d0ef58925ec234a965abce737cd2b64e8bb988b16ee1f2eb7cc6a`
- **Rationale:** Appendix explains titanium's density/strength/corrosion properties and 500 lb (707) vs 18,000 lb airframe usage.
- **Supporting Excerpts:** `p.70`: APPENDIX Titanium is a low-density, silver white metal and is important due to a combination of its lightness, strength and corrosion resistance. With a density half-way between that of aluminum and that of steel, titanium alloys are usuall... | `p.71`: designed to contain up to 90 percent titanium. There is even an increase in the use of titanium for modern civilian supersonic aircraft. Whereas only 500 pounds of titanium is used in each Boeing 707, there is 18, 000 pounds (9.2 percent of...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-tr-01` (CALIBRATION · `tr` · p.35)
- **Query:** İşleme testlerinde titanyumun kayma düzlemi kayma gerilmesi pirinç ile karşılaştırıldığında oran kaçtır?
- **Proposed `relevant_chunk_ids`:** `kc_1d182c409c7b80f1751349cf5a6ab653c8f190a916fc1e2dc46c13f7ccb546e7`
- **Rationale:** Cross-lingual numerical comparison targeting Table 2 shear stress (~2x) vs normal stress (~5–6x) ratios (p. 35).
- **Supporting Excerpts:** `p.35`: Table 2 is a summary of the shear plane results previously shown and shows that the ratio of shear stress for the two materials is only about two, whereas the ratio of compressive or normal stresses and nose forces for the same materials is...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-tr-02` (CALIBRATION · `tr` · p.51, p.52, p.53)
- **Query:** 1974 NASA çalışması titanyum işlerken titanyum-karbür ve oksit takım kaplamalarının neden yetersiz kaldığını belirtmektedir?
- **Proposed `relevant_chunk_ids`:** `kc_65fe970500713abfb51800fff7f921cbe0f8bfd2b84ec615851d7df4df36c63d`, `kc_8b2cb07dae60e1508a8a1a0b50392e918afac41660cd15f807d7389cd080dd88`, `kc_958874e86b4c7d16b7f9ee3ca0dc3fdd2a47effbccb458bebc2375b25db26af1`
- **Rationale:** Cross-lingual causal query on high cutting temperatures, chemical reactivity, and coating limits (pp. 51–53).
- **Supporting Excerpts:** `p.51`: G. The Effect of New Tool Materials and Surface Treatments on the Machining of Titanium Review. The high cutting temperatures, when machining titanium, are associated with the unusually high shear angles and hence high chip velocities, toge... | `p.52`: Suh [24] has shown that oxide treatment of tungsten carbide tools can increase tool life by up to 80 percent. So far he has had success using titanium dioxide, zirconium oxide, aluminum oxide, chromium sesquioxide, and tantalum oxide. Howev... | `p.53`: Titanium, therefore, is difficult to machine due to the lack of a suitable tool material to machine it with. Hopefully, a tool coating or material can be developed that will produce a suitable lubricating film that will protect the tungsten...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-tr-03` (CALIBRATION · `tr` · p.25, p.69)
- **Query:** Kesme hızı, yanak boşluk açısı ve yanak şeridi genişliği işleme sırasındaki dengeleyici kuvveti nasıl etkiler?
- **Proposed `relevant_chunk_ids`:** `kc_369c673a5531a283685d372958243783895b9b439da673f9f7b15dbcc2609198`, `kc_6a124023103456ffbdb82657306165724f1ad6853d7ff88b527f9903bd862a01`
- **Rationale:** Cross-lingual causal query on quadrature stabilizing force scaling with speed, clearance angle, and flank land (pp. 25, 69).
- **Supporting Excerpts:** `p.25`: amplitude of the quadrature component of thrust force in equation (16) for a given width-of-cut, w, and vibration amplitude, X, is still dependent on 1/ mX. A plot of R t/wX and 0t against 1/A or 1/y m should show that the dynamic cutting p... | `p.69`: The dynamic cutting tests demonstrate that the dynamic cutting force in the thrust direction due to flank contact is a quadrature stabilizing force, inversely proportional to the cutting speed, inversely proportional to flank clearance angl...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-tr-04` (CALIBRATION · `tr` · p.36)
- **Query:** Titanyum ve pirinç için talaşlı imalat testlerindeki normal basma gerilmeleri statik basma testleriyle nasıl karşılaştırılır?
- **Proposed `relevant_chunk_ids`:** `kc_6514722ff313dfacc5cb2dc268a3af96fa3ff721f34085a064d3a55899c2c644`
- **Rationale:** Cross-lingual comparison query targeting Table 3 machining vs static compression stresses (p. 36).
- **Supporting Excerpts:** `p.36`: TABLE 3. COMPARING THE MATERIAL PROPERTIES OBTAINED FROM MACHINING TESTS WITH THOSE FROM STATIC COMPRESSION TESTS Material Normal or Nose Force Static Compressive Per Unit Compressive Stress (N/m 2 ) Width (N/m) Stress+ (N/m 2) Brass 1.1 to...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-tr-05` (CALIBRATION · `tr` · p.31, p.32)
- **Query:** 16 rpm'de titanyum işlenirken statik kesme kuvvetleri ve burun kuvveti talaş açısına göre nasıl değişir?
- **Proposed `relevant_chunk_ids`:** `kc_3258479248e72227fd17b441bf97d1601dfd4925c1d1c64dc2f5aaebbd1e8c2f`, `kc_87848761249d13bc5e59d49009a00f5f472bc30f859edf4a3a892015b7e6e839`
- **Rationale:** Cross-lingual query on static titanium forces and nose force across 0–30 deg rake angles (pp. 31–32).
- **Supporting Excerpts:** `p.31`: 117 81 NOSE FORCE 162 122 NOSE FORCE 675 675 / MAT. = TITANIUM .4 450 ( 1 1.88mm N 16 r.p.m U IT: TITANIUM 225~ S225 w =1.88.. N = 16 r.p.m. 0 - 0 0 0.125 0.750 0 0.125 0.250 0.375 UNDEFORMED CHIP THICKNESS - t I (mm) UNDEFORMED CHIP THICKN... | `p.32`: a = 00 a = 120 a = 200 a = 300 117 81 50 32 / 162 122 101 146 080 135 o 0 Z MAT.: TITANIUM 45 w = 1.88 mm N = 16 r.p.m. 0 0 100 200 300 RAKE ANGLE (a) - DEGREES Figure 7. The variation of tool nose force with rake angle when machining titan...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-tr-06` (CALIBRATION · `tr` · p.46, p.47, p.48, p.49, p.50)
- **Query:** Titanyumda dinamik kesme basıncı ve takım-iş parçası teması talaş açısı ile yanak şeridine göre nasıl değişir?
- **Proposed `relevant_chunk_ids`:** `kc_235b3350b4c7e53888cb459af5cfa70c1671b7cc4b2527cf4edc0eb67a07a265`, `kc_3ff61dfb803bfc87781c84aa2985f20ed6a4d6b8f7bebaea44fd85f06a82e40b`, `kc_490b3ee4ced8b50a55aec71c9b5e6f0d6610621a6baaafce89d9a699e15f1c34`, `kc_83d714d3b46b0b60e56580a7faa0a36de265f1fd70b3ed47c109ab57f18a7f7e`, `kc_d57201c206dd2acb9a88fd92d40a6ce2d64ed047484f51967904887c0b41e7ad`
- **Rationale:** Cross-lingual query on titanium dynamic thrust pressure and contact behavior (pp. 46–50).
- **Supporting Excerpts:** `p.46`: 4200 2800 Z 1400 0 UJ 0 I- 0o. INVEE OF WAVELENGTH 1A(m 1 ) I ~ kq- O - LN2 ) r00 1m6 2 17.00MATERIAL - TITANIUMTHEORY INVERSE OF WAVELENGTH 1/7Nd. 1 400 -0 40 SINVRS OF WAVELENGTH 1 N in the thrust direction - titanium. C34 | `p.47`: 1800 1 / Tm = 7.00 f Tm = 17.00 SOLID POINTS - TOOL/WORKPIECE CONTACT 1350 THEORY Ot = ten-1 F 2rnkt I LYmkq J Skq = 98 X 106 N/m 2 kt = 1.2 X 106 N/m- deg. et 900 I 450 I TOOL/WORKPIECE CONTACT 0 0 160 320 480 INVERSE OF WAVELENGTH 1/yX Fi... | `p.48`: z MAT: TITANIUM 00 a100 Ym.5800 = 15.a° [O a = 20 Y am= 17.00 - 28002800 a = 30' Ym = 15.90 kq = 0-224 X 106 N/n 2 - due to rake angle variation k t= 1.2 X 106 N/m - dee. - I 5 I- " N 1400 I- U I 0 > CONTACTz TOOL/WORKI ECE 0 0 800 1600 240... | `p.49`: O = 0.19 mm . = 0.11 mm S= 0.022mm(SHARP) MAT.- TITANIUM 2800 I- (O w X cc z14002u C. Z 0 40 O 01-0 0 40 80 120 INVERSE OF WAVELENGTH 1/A (m-1) Figure 19. Effect of flank land (1) on dynamic cutting pressure in thrust direction - titanium. ... | `p.50`: 42 X 108 oI I / CI-- - 7 X 108 SMAT.-TITANIUM THEORY O = 0.19 mm Rt 2kt 2 \ 2 = 0.11mm wX q2 O = 0.022 mn kq = 98 X 106 N/M2 7X10 7 7 X 10 7 kt' = 2.2 X 1015 N/M 3 - deg. 7.5 X 10" k 2.5 X 10 2.5 X 10-6 2.5 X 10.5 e 2/X (m) Figure 20. The v...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-tr-07` (CALIBRATION · `tr` · p.60)
- **Query:** Titanyum ve pirinç işlemede TiC kaplı takım burun kuvvetleri geleneksel taşlanmış ve leplenmiş takımlarla nasıl kıyaslanır?
- **Proposed `relevant_chunk_ids`:** `kc_08bf3e6514bf7ee36709071becee4d7d1b0aad293bfe3e03a6f5207d47d7da06`
- **Rationale:** Cross-lingual query targeting Table 5 nose force comparison for TiC-coated vs ground/lapped tools (p. 60).
- **Supporting Excerpts:** `p.60`: TABLE 5. TOOL NOSE FORCES FOR A TiC COATED TOOL COMPARED TO CONVENTIONALLY GROUND OR LAPPED TOOLS Machining Machining Titanium Brass Conventionally Lapped TiC Coated Ground Tool Tool Tool Thrust Force (N) 27 162 50 122 C uttingForce (N) 81 ...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-tr-08` (CALIBRATION · `tr` · p.67, p.68)
- **Query:** Titanyum işlerken takım sıcaklığını düşürmede ve C2 karbür takım kırılmasını geciktirmede hangi soğutma yöntemi en etkilidir?
- **Proposed `relevant_chunk_ids`:** `kc_106ed677e79740a688356914234abd4b7ffad67b736be2d53f79bc6e3a3d4416`, `kc_367ec9cdae68320ee2e6b498b3165ae52d14dceb370bc2b4ffb3c7d3cc675ecd`
- **Rationale:** Cross-lingual diagnostic query on spray mist, flood, through-the-tool, and air coolant performance (pp. 67–68).
- **Supporting Excerpts:** `p.67`: 100 O SPRAY MIST - 100 psi A FLOOD COOLANT V SPRAY MIST - 30 psi ]O AIR ONLY - 100 psi 80 X THROUGH -THE-TOOL COOLANT LU S TEMPERATURE PROFILE ABOVE SAMBIENT WHEN MACHINING LU WITH NO COOLANT MAT. TITANIUM 60 -TOOL. H. S. S. S0 s = 13.2 m/m... | `p.68`: I TOOL BREAKDOWN 0.125 -0.125 O FLOOD COOLANT a &A SPRAY MIST SV NO COOLANT AO O MAT: TITANIUM AO = 55 m/minS TOOL: C2 CARBIDE 9 = 0.125 mm/rev. Z w = 1.25 mm U. 0 I I 0 60 120 TIME (mins) Figure 30. Flank wear land against time curves, wit...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-tr-09` (CALIBRATION · `tr` · p.66)
- **Query:** Soğutma sıvısı karşılaştırma testlerinde kullanılan HSS takım geometrisi açıları nelerdir?
- **Proposed `relevant_chunk_ids`:** `kc_b20650cad72de3ece4e12c422a6cab2c360aa7267a688f93b5ae25b19c211713`
- **Rationale:** Cross-lingual factual query on HSS rake, relief, clearance, and cutting edge angles (p. 66).
- **Supporting Excerpts:** `p.66`: H. S. S. Tooling was used for these tests with the following tool geometry: Side rake = 10 deg Back rake = 10 deg End relief = 3 deg End clearance = 8 deg Side relief = 3 deg Side Clearance = 8 deg Side cutting edge = 3 deg End cutting edge...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`

### `q-cal-tr-10` (CALIBRATION · `tr` · p.70, p.71)
- **Query:** Havacılık gövdelerinde titanyum kullanımının Boeing 707 dönemine kıyasla artmasının temel malzeme nedenleri nelerdir?
- **Proposed `relevant_chunk_ids`:** `kc_9c43a34bd5c87ec83cfacce4c217c6de06db976197661c4aceebd5cfc00a7a17`, `kc_b8983f39395d0ef58925ec234a965abce737cd2b64e8bb988b16ee1f2eb7cc6a`
- **Rationale:** Cross-lingual query on titanium density/strength/corrosion advantages and aerospace airframe growth (pp. 70–71).
- **Supporting Excerpts:** `p.70`: APPENDIX Titanium is a low-density, silver white metal and is important due to a combination of its lightness, strength and corrosion resistance. With a density half-way between that of aluminum and that of steel, titanium alloys are usuall... | `p.71`: designed to contain up to 90 percent titanium. There is even an increase in the use of titanium for modern civilian supersonic aircraft. Whereas only 500 pounds of titanium is used in each Boeing 707, there is 18, 000 pounds (9.2 percent of...
- **Review:** `[ ] APPROVE  [ ] MODIFY  [ ] REJECT` | **Final IDs:** `__________` | **Notes:** `______`
