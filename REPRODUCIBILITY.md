# Reproducibility guide


## 1. Verify the distributed artifact

```sh
python3 verify_release.py
```

Python 3.10+ is required. No external library is needed for this check. The utility independently reconstructs selected conservation identities and group statistics using the included branch results and executes the original Stage 08 analytical boundary tests with synthetic inputs. The archived Stage 10 run additionally covers all reported paired comparisons and relaxed upper bounds. The utility does not re-run every original stage or re-fit a measurement model.

For POSIX systems, `sha256sum --strict -c SHA256SUMS.txt` is an additional check.

## 2. Figure environment

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

The package records the figure-generation library versions available during packaging, not a full lock for the original experiments. See `docs/PYTHON_IMPORTS.txt` for an inventory of imports. Earlier measurement-processing scripts may require additional packages; install only after checking their requirements.

## 3. Original workflow

Stages 01–02 define physical and converter models. Stages 03A–03F process original datasets, reconcile IDs, characterize losses and derive service reference inputs. Stages 04–07 use measured-profile replays and synthetic outages. Stages 08–09 add coordinated networks and hardware sensitivity. Stage 10 verifies the resulting records and explores new synthetic arrival sequences. Stage 11 generates the publication figures. Each frozen script retains its original run-relative structure; inspect its arguments and input checks before invoking it. Do not overwrite frozen outputs when experimenting.

Some essential raw-data and intermediate dependencies (including original session mapping, energy windows, test predictions and measured minute demand) are intentionally absent. The original figure generator and full Stage 10 verifier therefore require reconstruction of excluded inputs. Any anonymized or redacted source copy is explicitly identified in `SOURCE_MANIFEST.csv`; such a copy may need path adjustment before rerunning. For Figures 4–6, 9 and 10, aggregate plot inputs are included under Stage 11 `figure_data/`; Figures 1, 7 and 8 are conceptual.

## 4. Independent reconstruction vs. empirical validation

The included verification tests establish internal consistency of saved model results, not hardware certification, an independently measured city model or demonstrated emergency service continuity. Fresh arrival sequences reuse the same empirical source and pre-outage states. The reduced archive has not been validated as a clean-environment end-to-end reproduction of the original raw-data pipeline. Treat the research as an illustrative design framework.

## Extended release

See docs/EXTENDED_REPRODUCIBILITY.md for the v1.1.0 reconstruction procedure.
