# Releasing to PyPI

This page is for the maintainer. It says what is ready for the first PyPI release of `codeithax`, the
one-time setup only the owner of the PyPI and GitHub accounts can do, and the steps of each release.

## What is ready

- **The name.** `codeithax` and `codeithax-jupyter` were still free on PyPI and TestPyPI on 2026-12-23. Nothing reserves a
  name until the first upload, so the first release takes it.
- **The build.** `scripts/build_release.sh` builds the web app, then the wheel and the sdist from the
  source tree, and `scripts/check_wheel.py` refuses a build that PyPI should not get: wrong names or tag,
  no web app, block harness, schemas or licence, a shipped `.env`, `node_modules` or tests, or a
  description PyPI would show wrong (not Markdown, empty, a relative link or image, a missing project
  link).
- **The page on PyPI.** The description is the README. PyPI shows it without the repository around it, so
  `hatch_build.py` rewrites each relative link to the file on GitHub at the release tag
  (`…/blob/v<version>/docs/…`) and each image to the raw file (`raw.githubusercontent.com/…/v<version>/…`).
  The sidebar links (home page, documentation, source, issues, releases) come from `[project.urls]` in
  `pyproject.toml`.
- **The pipeline.** Pushing a tag `v<version>` runs `.github/workflows/release.yml`: build and check,
  install the wheel on Linux, macOS and Windows and run `codeithax doctor` and `codeithax index sample`, then a
  GitHub release, then the upload to PyPI once the owner approves it (setup below).

Build and check a release locally at any time, without publishing anything:

```bash
scripts/build_release.sh             # dist/codeithax-<version>-py3-none-any.whl and dist/codeithax-<version>.tar.gz
uvx twine check dist/*               # PyPI's own check of the description
```

## One-time setup (the owner)

These need the owner's accounts, so no agent does them.

1. **A PyPI account** with two-factor authentication, at <https://pypi.org/account/register/>.
2. **A trusted publisher**, so the workflow uploads with a short-lived token and no API token is stored
   anywhere. On PyPI, open *Your account → Publishing → Add a new pending publisher* and enter: project
   name `codeithax`, owner `Gravelaw`, repository `Code-Ithax`, workflow `release.yml`, environment
   `pypi`. A pending publisher turns into the project on the first upload.
3. **A GitHub environment `pypi`** (repository *Settings → Environments → New environment*), with
   yourself as a required reviewer, so each upload waits for your click after the install checks pass.
   Under *Deployment branches and tags*, allow only tags matching `v*`.
The upload itself is the `pypi` job at the end of `.github/workflows/release.yml`. It runs after the
GitHub release, uploads the same wheel and sdist that were installed on three systems, and checks nothing
out (so the SHA-256 checkout does not matter there). It also uploads signed attestations of where the files
were built. Make the `pypi` environment (step 3) before the trusted publisher (step 2): a job that names an
environment that does not exist yet gets a new one with no required reviewer, so with the publisher in
place the upload would run without asking. Without the publisher, the job fails and nothing reaches PyPI.

## Each release

1. **Pick the version.** Versions on PyPI can never be reused, even after a file is deleted. The first
   upload should be `0.1.0` (0.x versions are GitHub pre-releases until 1.0).
2. **Open a pull request** that sets `version` in `pyproject.toml` and, for the first PyPI release, says
   so to readers:
   - `README.md`: the status note ("There is no PyPI package…") and the quick start, which becomes
     `uv tool install codeithax` (or `pipx install codeithax`), with building from a clone below it;
   - `docs/guides/first-run.md`: "From PyPI (later)" becomes the first way to install;
   - `docs/product/architecture.md` and `docs/traceability.md` (NFR-12): installing from PyPI works.

   Run `scripts/build_release.sh v<version>` on the branch; it must end with "publishable build".
3. **Merge it**, then tag the merge commit on `main` and push the tag:

   ```bash
   git fetch origin main
   git tag -a v0.1.0 -m "Code-Ithax 0.1.0" origin/main
   git push origin v0.1.0
   ```

   The workflow refuses a tag whose commit is not on `main` or that does not match the version.
4. **Approve the upload** when the `pypi` job waits for you (*Actions → release → Review deployments*).
5. **Check it as a user would**, in a fresh shell:

   ```bash
   uv tool install codeithax==0.1.0
   codeithax doctor
   ```

   and read <https://pypi.org/project/codeithax/>: the screenshot shows and the links open.

### By hand

If the upload job cannot be used, the owner can upload the files of a GitHub release by hand with a token scoped
to the project (create it on PyPI under *Account settings → API tokens*; never commit or paste it):

```bash
gh release download v0.1.0 --repo Gravelaw/Code-Ithax --dir dist --pattern 'codeithax-*'
UV_PUBLISH_TOKEN=pypi-… uv publish dist/*
```

The very first upload cannot use a project-scoped token (the project does not exist yet); use the
trusted publisher, or an account-wide token once and replace it with a project-scoped one.

### If a release is broken

Yank it on PyPI (*Manage → Releases → Options → Yank*): installers skip it unless it is pinned, and
nothing is deleted. Fix forward with the next patch version.

## Not covered yet

- **`codeithax-jupyter`**, the Jupyter server extension in `jupyter/`, is a second package. Its wheel must
  carry the built JupyterLab extension and panel page, so it needs its own build and check before it goes
  to PyPI; until then it installs from a clone with `pip install ./jupyter`.
- The VS Code extension goes to the Marketplace and Open VSX, not PyPI. Its package is named `codeithax`
  (ID `codeithax.codeithax`, ADR-60 addendum 6). `pnpm --filter codeithax package` (a pinned
  `@vscode/vsce`) builds `web/packages/vscode/codeithax.vsix` after `pnpm --filter codeithax build`, and
  every CI run keeps it as the `codeithax-vsix` artifact. Publishing it needs the `codeithax` publisher on
  the Marketplace and a namespace on Open VSX.
