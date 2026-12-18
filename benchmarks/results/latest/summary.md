# Linux benchmark

Studio is the reference. Screening targets only. No speed ranking across different work. Times in seconds, signed residuals in SI.

Screening targets are 0.1 K, 0.1 kPa, 0.001 molar vapor fraction and 0.001 per mole fraction. Flows and duties use 0.1% of the absolute reference, scaled to inlet flow or total duty at zero.

Cold time covers worker startup, probe, build, initialization and first solve. First solve and forced median/range use each engine's solve timer. Studio times only the final IPOPT primary solve after an untimed rebuild and, for `column` and `mixer-flash`, untimed initialization. DWSIM, NeqSim and BioSTEAM time the full flowsheet calculation from reset inputs. Forced times cover three re-solves after one discarded warmup.

| Case | Engine | Status / reason | Checks | Cold | Solve | Forced median [range] | Closure mol/s, kg/s, W | Optimization |
|---|---|---|---|---|---|---|---|---|
| flash | studio | solved | pass | 2.12896 | 0.0312151 | 0.0305618 [0.0305496, 0.0315952] | 9.23e-12, 2.2382e-13, -2.1933e-07 | native (tested) |
| loop | studio | solved | pass | 2.0388 | 0.0226354 | 0.022931 [0.0227107, 0.0230594] | 0, 2.7756e-17, -1.1642e-10 | native (tested) |
| column | studio | solved | pass | 9.19667 | 0.171567 | 0.165155 [0.16366, 0.168439] | -7.3297e-10, -2.1578e-10, 0.003804 | native (tested) |
| mixer-flash | studio | solved | pass | 2.85482 | 0.0175689 | 0.0177367 [0.017563, 0.018206] | 5.3575e-12, 4.2233e-13, 7.6042e-07 | native (tested) |
| flash | dwsim | solved | pass | 2.28417 | 0.242796 | 0.0144191 [0.0132602, 0.0164368] | 0, -1.4473e-08, -0.11188 | native (untested) |
| loop | dwsim | solved | pass | 2.35599 | 0.349854 | 0.121929 [0.100492, 0.122517] | -0.00011455, -2.6813e-06, -0.053962 | native (untested) |
| column | dwsim | solved | pass | 2.36127 | 0.448416 | 0.112974 [0.112405, 0.130914] | 1e-10, 6.0625e-08, 5.3179e-07 | native (untested) |
| mixer-flash | dwsim | solved | pass | 2.13895 | 0.174868 | 0.0051118 [0.005017, 0.0055046] | 0, 6.9325e-11, 0.00092496 | native (untested) |
| flash | neqsim | solved | pass | 1.34171 | 0.051679 | 0.004482 [0.00382926, 0.00501058] | 0, 3.1086e-15, 0.00057762 | unknown (untested) |
| loop | neqsim | solved | pass | 1.60707 | 0.0787829 | 0.0213339 [0.0143271, 0.0271446] | -1.1921e-06, -2.2469e-08, -0.0016488 | unknown (untested) |
| column | neqsim | unsupported No matched rigorous ideal tray model with both traffic ratios | — | — | — | — | — | unknown (untested) |
| mixer-flash | neqsim | unsupported PR does not match the required ideal Raoult VLE | — | — | — | — | — | unknown (untested) |
| flash | biosteam | unsupported Ideal VLE lacks the specified zero-kij Peng-Robinson flash | — | — | — | — | — | unknown (untested) |
| loop | biosteam | unsupported No matched PR compressor and isenthalpic recycle system | — | — | — | — | — | unknown (untested) |
| column | biosteam | unsupported No matched rigorous tray model with both traffic ratios | — | — | — | — | — | unknown (untested) |
| mixer-flash | biosteam | solved | pass | 14.0615 | 0.0219105 | 0.00157145 [0.00147479, 0.00162343] | 0, 0, 2.3283e-10 | unknown (untested) |
| flash | openmodelica | unavailable OpenModelica compiler omc missing from PATH | — | — | — | — | — | unknown |
| loop | openmodelica | unavailable OpenModelica compiler omc missing from PATH | — | — | — | — | — | unknown |
| column | openmodelica | unavailable OpenModelica compiler omc missing from PATH | — | — | — | — | — | unknown |
| mixer-flash | openmodelica | unavailable OpenModelica compiler omc missing from PATH | — | — | — | — | — | unknown |

## flash · dwsim vs Studio

- Feed feed — 7 within_target
- Prediction liquid — 7 within_target
- Prediction throttled — 7 missing
- Prediction vapor — 2 target_miss, 5 within_target
- Duties — 1 missing_scale

## loop · dwsim vs Studio

- Feed feed — 7 within_target
- Prediction compressed — 7 within_target
- Prediction cooled — 7 within_target
- Prediction mixed — 7 within_target
- Prediction product — 7 within_target
- Prediction recycle — 7 within_target
- Prediction split — 7 within_target
- Prediction tear_out — 7 missing
- Duties — 2 within_target

## column · dwsim vs Studio

- Feed feed — 1 target_miss, 6 within_target
- Prediction bottoms — 5 target_miss, 2 within_target
- Prediction distillate — 4 target_miss, 3 within_target
- Duties — 1 target_miss, 1 within_target
- Stage 1 — 2 missing, 2 target_miss, 1 within_target
- Stage 2 — 4 target_miss, 1 within_target
- Stage 3 — 4 target_miss, 1 within_target
- Stage 4 — 4 target_miss, 1 within_target
- Stage 5 — 4 target_miss, 1 within_target
- Stage 6 — 4 target_miss, 1 within_target
- Stage 7 — 4 target_miss, 1 within_target
- Stage 8 — 4 target_miss, 1 within_target
- Stage 9 — 4 target_miss, 1 within_target
- Stage 10 — 5 target_miss
- Stage 11 — 5 target_miss
- Stage 12 — 5 target_miss

## mixer-flash · dwsim vs Studio

- Feed feed1 — 7 within_target
- Feed feed2 — 7 within_target
- Prediction heated — 1 target_miss, 6 within_target
- Prediction liquid — 4 target_miss, 3 within_target
- Prediction mixed — 1 target_miss, 6 within_target
- Prediction vapor — 4 target_miss, 3 within_target
- Duties — 1 target_miss, 2 within_target

## flash · neqsim vs Studio

- Feed feed — 7 within_target
- Prediction liquid — 1 target_miss, 6 within_target
- Prediction vapor — 5 target_miss, 2 within_target
- Duties — 1 missing_scale

## loop · neqsim vs Studio

- Feed feed — 7 within_target
- Prediction compressed — 7 within_target
- Prediction cooled — 7 within_target
- Prediction mixed — 7 within_target
- Prediction product — 7 within_target
- Prediction recycle — 7 within_target
- Prediction split — 7 within_target
- Duties — 2 within_target

## mixer-flash · biosteam vs Studio

- Feed feed1 — 7 within_target
- Feed feed2 — 7 within_target
- Prediction heated — 1 target_miss, 6 within_target
- Prediction liquid — 2 target_miss, 5 within_target
- Prediction mixed — 7 within_target
- Prediction vapor — 2 target_miss, 5 within_target
- Duties — 1 target_miss, 2 within_target
