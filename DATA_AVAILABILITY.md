# Data availability and attribution

## EPFL Level-3 EV charging dataset

- Original repository: https://github.com/DESL-EPFL/Level-3-EV-charging-dataset
- Pinned research revision: `680bc3bb751f86a47db32a5641f09dcfa079caae`
- Associated analysis reference: Simolin et al., “Analysis and modelling of DC fast-charging profiles of heterogeneous EVs,” Transportation Engineering, 2025, https://doi.org/10.1016/j.treng.2025.100350.
- Obtain the original files from the source. The measured ac power and vehicle counter increments have distinct boundaries. Preprocessed samples are not instantaneous telemetry.

To retrieve the pinned source (requires Git and internet):

```sh
mkdir -p stage03a/raw
git clone https://github.com/DESL-EPFL/Level-3-EV-charging-dataset stage03a/raw/epfl
git -C stage03a/raw/epfl checkout 680bc3bb751f86a47db32a5641f09dcfa079caae
```

## Dortmund charging measurements

- Original archive record: https://doi.org/10.5281/zenodo.14065331
- Retrieve `measurements.csv`, `parameters.csv`, and `dataset_merged.zip` from that record and place them in `stage03a/raw/dortmund/`.

The archived Stage 03A report records these original input checksums. These files are not included in this release:

```text
99e9d10555b01d72b89d60099af57add3d80fd28d75f6a17b945d52eb54cb155  stage03a/raw/dortmund/dataset_merged.zip
3f5030134f0ef40abf9716fb0301f16ab64af71d9ca688e2282de66164ae029f  stage03a/raw/dortmund/measurements.csv
16c60ab66160c0c04d869e6fdff31c8597ca18d791e6eeb0ff2dbc86b37e173c  stage03a/raw/dortmund/parameters.csv
a0a489e2897ec79235ed914376ab7751ab21c68418543234a60042eaee73a89c  stage03a/raw/epfl/Measurement_data.xlsx
b886943bf86520f24f5a53870886c4c43709d265cbebdd65e1345321e22cc192  stage03a/raw/epfl/Session_data.xlsx
```

## Redistribution and rights

No raw dataset, individual charging-session table or chronological measured load trace is redistributed. The selected simulated branch summaries, derived statistics and figures depend on the original measurements. The reference-group identifier is removed from the Stage 07C service reference table. The original detailed empirical plotting tables for Figures 2 and 3 are excluded; the rendered figures and their source code are provided. The release candidate does not establish that all derived materials are freely redistributable. Confirm the original license terms, attribution requirements, institutional permissions and any publisher restrictions before publication. No third-party material is relicensed by this package.
