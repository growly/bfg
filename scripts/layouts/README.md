# Layout gallery

CI draws the layout of every generator on each push and publishes the pictures
to GitHub Pages. Pull requests get a comment with before and after pictures of
the layouts they change.

Each commit's page also has the waveforms and measurements from its simulations,
which come from `simulation/run_simulations.py`. See `simulation/README.md`.

* `render_layouts.py` runs the generators and draws the pictures. The list of
  generators, and the parameters used for those that can't run with their
  defaults, is at the top. Add new generators there. Large ones also need adding
  to the `layouts` job's matrix in `.github/workflows/ci.yml`.
* `gallery.py` maintains the website, which is stored on the `gh-pages` branch.
  It keeps the last 30 commits on `master` and the newest on each other branch.
* `.github/workflows/layouts.yml` publishes the site and writes the comments. It
  always runs from `master`, so changes to it or `gallery.py` have no effect
  until they are merged.

GDS files are attached to each CI run as artifacts.

## Setup

In the repository's settings, under Pages, set the source to "GitHub Actions".

## Drawing layouts locally

From the root of the repository, with its submodules checked out:

```
pip install -r scripts/layouts/requirements.txt
python3 scripts/layouts/render_layouts.py --bfg build/bfg --out /tmp/layouts small
```

Instead of `small` give `large`, `all` or the names of generators.
