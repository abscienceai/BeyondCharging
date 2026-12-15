
# Extended computational artifact

The v1.1.0 extension preserves all earlier numerical
references and adds verified aggregate analyses.

## Archived inputs

The extended analysis files are curated from the
four successful research runs. Original terminal logs
and the isolated solver environment are excluded.

The 64,800-row hardware branch table is stored as
`power_electronics_branches.csv.gz` to stay within
a conservative browser-upload file-size budget.

## Extended verification

Run:

```sh
python3 verify_extended.py
```

The verifier restores the compressed CSV in a temporary
directory and executes the frozen integrated analysis.

It compares reconstructed CSV records using exact
string equality and numerical tolerances of 1e-7
absolute and 1e-10 relative.

This is a reconstruction from existing derived outputs,
not a new execution of the complete measurement-processing
pipeline or the original network optimization experiments.

## Figure generation

```sh
python3 publication/create_figures.py . regenerated_figures
```

The four additional figures are generated in PDF,
PNG and TIFF formats at 600 dpi for raster output.