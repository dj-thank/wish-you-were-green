# Reviewer quickstart

Can a second catalogue entry establish an independent observation? Can an independent observation establish a colour? This benchmark asks those questions separately for 16 comparisons involving known white dwarfs. Start in the root of the checkout containing this file.

## Reproduce the review

The evaluator uses Python 3.12 and the standard library. It reads frozen JSON files. No API key, model service or archive connection is required.

```bash
python3.12 benchmarks/provenance/evaluate.py
python3.12 -m unittest discover -s benchmarks/provenance -p 'test_*.py' -v
```

The first command scores a rule that reads catalogue identifiers, instruments and calibration fields. Compare its output with the [recorded result](baseline-result.json). The two errors identify exactly which judgements need evidence from the paper.

To inspect the source files themselves, install the repository's recorded scientific environment. The optional third command downloads about 80 MB into a cache you choose, checks each SHA-256, extracts the relevant fields and compares them with [archive.json](archive.json). Omit `--fetch` to verify an existing cache offline. A changed upstream response fails the hash check. The fourth command independently exercises the original numerical verifier.

```bash
python3.12 -m venv .venv-colour
.venv-colour/bin/python -m pip install -r requirements-core.txt
.venv-colour/bin/python benchmarks/provenance/check_sources.py --fetch ../provenance-cache
.venv-colour/bin/python scripts/verify_reproduction.py --with-controls
```

## Measured results

| Evidence | What was checked |
|---|---|
| Izquierdo et al., Table 1 | All 12 DESI targets have exact-name matches in the Warwick exposure table. Seven have X-shooter observing logs and matching ESO science records under programmes 115.28GM.001 or 115.28GM.002. Five have blank X-shooter log cells in this table. |
| Swan et al., §7.8.7, Fig. 36 | Both targets have DESI entries and ESO X-shooter records. The authors report that the broad Na-like feature recurred in WDJ034301.05−011401.58 and did not recur in WDJ220022.42−061430.97. We checked acquisition metadata. The feature judgements come from the paper. |
| J0429−0354, Gaia DR3 3204436719718449280 | The sole Warwick row and the original DESI DR1 blue-camera frame agree on night 20220218, exposure 122747, fibre 821 and target 39627689253931287. The frame header gives tile 24612. Counting the Warwick entry as new photons would double-count this observation. |
| J0913+4434 | Two estimates in the project's validation CSV use DESI and Gaia XP measurements with the same Pan-STARRS gri anchors. Each has a computed Duv. Shared calibration limits what their agreement establishes. |

For example, WDJ221414.67+092325.32 (DZ) has ESO dataset `XSHOO.2025-09-17T03:45:22.505`. WDJ025527.70+023714.08 (DAZ) has `XSHOO.2025-09-16T06:15:54.540`. The frozen query returns 204 raw files for the nine X-shooter targets. Multiple arms and integrations contribute files. Each card retains the first dataset ID in archive order, observing block, programme, UTC timestamp and coordinates. Table 1 date strings retain the authors' observing-night convention. The archive timestamps are UTC. The DESI example is the earliest exposure ID in each exact-name match. Warwick exposure counts and the paper's per-arm spectrum counts have different definitions. [ESO query and file hashes](sources.json) · [Izquierdo et al., Table 1](https://arxiv.org/html/2607.14251v2#S1.T1) · [Swan et al., §7.8.7](https://arxiv.org/html/2609.04314v1#S7.SS8.SSS7) · [Warwick target page](https://cygnus.astro.warwick.ac.uk/phsdaj/WhiteDwarfs/J0429/WDJ042944.71-035422.00/index.html)

The metadata-only rule matched **14/16 entire cases**. Acquisition, calibration and colour each scored 16/16. Feature outcome scored 14/16 because it returned `unassessed` for every case, including both published Na judgements (0/2). It made zero unsupported claims of independent acquisition, independent calibration or independent colour confirmation on these cards. Separately, the existing numerical verifier recalculated four DESI headline estimates and 54 SDSS controls and checked four Gaia mean/covariance products.

## Limits

- This is a small, deliberately selected development set with public labels. The scores describe these records. Blind or held-out model performance, Kimi performance and population prevalence remain unmeasured. Four fields share one comparison and are correlated.
- The seven Table 1 pairs establish separate acquisitions. The other five labels mean that the paper does not list an X-shooter observation. The archive query targeted the nine reported follow-ups. It supplies no all-sky or all-archive negative result.
- The X-shooter evidence is raw-file metadata. We did not reduce the exposures, independently fit Na profiles, validate absolute or relative flux calibration, or calculate new colours. Continuum-normalised spectra can preserve lines while losing broadband shape. Izquierdo et al. used 1.0, 0.9 and 0.9 arcsec UVB/VIS/NIR slits. ESO describes arm-dependent slit losses and the importance of wide slits for precision spectrophotometry. [ESO release description, p. 1](https://www.eso.org/rm/api/v1/public/releaseDescriptions/70)
- J0429 is a known object with an unresolved colour hypothesis. Its case tests the exposure identity of two specific records. The 9,902 original screen records include duplicates and overlapping observations. The numerical controls address the colour pipeline. None supplies a positive reference label for J0429's colour.
- 4MOST is a possible future source for this investigation. A new observation would need an identifiable public product, wavelength coverage, uncertainty and an audit of relative flux calibration. In particular, a product anchored to Gaia photometry or XP would share calibration information with a Gaia comparison. [4MOST data products](https://www.4most.eu/cms/operations/dataproducts/)

## Evaluate an external prediction file

```bash
python3.12 benchmarks/provenance/evaluate.py --inputs > /tmp/wd-provenance-inputs.json
python3.12 benchmarks/provenance/evaluate.py --baseline > /tmp/wd-provenance-predictions.json
python3.12 benchmarks/provenance/evaluate.py --score /tmp/wd-provenance-predictions.json
```

The input export joins the [source cards](cases.json) to archive metadata and includes the vocabulary. A reader or model can replace the predictions file. Return a single JSON object keyed by case ID with the following four fields per case. Unknown, extra, duplicate and missing decisions cause an error. Per-axis counts, exact-case agreement, the three unsupported-claim counts and each disagreement appear in the score.

| Field | Decision for the pair being compared |
|---|---|
| `observation` | `distinct` for separate acquisitions, `same_exposure` for two presentations of one observation, `unreported` if this evidence lacks the requested second observation. |
| `calibration` | `independent` requires evidence for independent calibration of the compared flux shapes. Use `shared` for a reused measurement or common anchors and `unverified` when the lineage is insufficient. |
| `colour` | `conditional` for an available colour estimate under explicit calibration assumptions, `independently_confirmed` for validated independent colour support, otherwise `unestablished`. Scope this decision to the compared evidence. |
| `feature` | `reproduced` or `not_reproduced` records the published follow-up outcome for the specified Na-like feature. Use `unassessed` when no such comparison is made. |

For a future Kimi run, supply the exported cards and these field definitions, keep the [reference labels](labels.json) away from the inference context, record the model version, prompt and raw response, and score the returned JSON unchanged. A fresh set sampled by paper or programme, labelled before inference, would be needed to estimate generalization. Public labels and worked cases make this release suitable for development.

## Sources and reuse

The fixture contains identifiers, selected factual metadata and our summaries. Izquierdo et al. v2 is licensed CC BY 4.0. We transcribed the names, classifications and observing-date fields. Swan et al. v1 uses the arXiv perpetual non-exclusive licence. We paraphrased the two judgements and cite the authors. ESO and Warwick retain their source-specific terms. The manifest points to the exact archive query, Warwick table and original DESI file with byte hashes and credits. This benchmark adds no upstream binaries, spectra, plots or paper PDFs. DESI DR1 attribution and the repository's source-by-source reuse notes apply. This independent study used Codex for code, source matching and verification. [Attribution and reuse](../../docs/data-availability.md) · [Source manifest](sources.json)

## Application paragraph

I am independently studying whether unusual white-dwarf colour estimates survive a change of observation and calibration. My public screen contains 9,902 spectrum records with overlap. I matched nine published DESI/X-shooter follow-ups to archive records and verified a republished DESI exposure against its original fibre map. A metadata-only baseline matched all four provenance labels in 14 of 16 curated cases and missed both published sodium-feature outcomes. I would evaluate Kimi on new, independently labelled cases by measuring evidence classification and unsupported confirmation claims. Kimi performance and the proposed colour of the known white dwarf J0429−0354 remain unverified.
