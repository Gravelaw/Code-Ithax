# Releasing to PyPI

This page is for the maintainer. It says what is ready for the first PyPI release of `code-ithax`, the
one-time setup only the owner of the PyPI and GitHub accounts can do, and the steps of each release.

## What is ready

- **The name.** The package is `code-ithax` on PyPI (the owner's choice, 2026-12-23; it was free then).
  Nothing reserves a name until the first upload, so the first release takes it. Only the PyPI name has
  the hyphen: the command is `codeithax`, the import is `import codeithax`, and the files are
  `code_ithax-<version>-py3-none-any.whl` and `code_ithax-<version>.tar.gz`. So people install with
  `uv tool install code-ithax` (or `pipx install code-ithax`), and a one-off run without installing is
  `uvx --from code-ithax codeithax …` (`pipx run --spec code-ithax codeithax …`): a bare `uvx codeithax`
  would look for a package called `codeithax`, which is not ours.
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
scripts/build_release.sh             # dist/code_ithax-<version>-py3-none-any.whl and dist/code_ithax-<version>.tar.gz
uvx twine check dist/*               # PyPI's own check of the description
```

## One-time setup (the owner)

These need the owner's accounts, so no agent does them.

Do them in this order: the `pypi` environment must exist before PyPI trusts the workflow. A job that
names an environment that does not exist yet gets a new one with no required reviewer, so with the
publisher in place the upload would run without asking.

1. **A PyPI account** at <https://pypi.org/account/register/>, with two-factor authentication on
   (<https://pypi.org/manage/account/two-factor/>); PyPI needs it to publish.
2. **A GitHub environment `pypi`** (<https://github.com/Gravelaw/Code-Ithax/settings/environments/new>),
   with yourself as a required reviewer, so each upload waits for your click after the install checks
   pass. Leave *Prevent self-review* off, or you cannot approve a release you tagged. Under *Deployment
   branches and tags*, allow only tags matching `v*`, and save the protection rules.
3. **A trusted publisher**, so the workflow uploads with a short-lived token and no API token is stored
   anywhere. At <https://pypi.org/manage/account/publishing/>, *Add a new pending publisher* on the GitHub
   tab: PyPI project name `code-ithax`, owner `Gravelaw`, repository name `Code-Ithax`, workflow name
   `release.yml`, environment name `pypi`. Fill the environment in: left empty it shows as *(Any)*, and
   PyPI would then accept an upload from the workflow without the approval gate. A pending publisher turns
   into the project on the first upload.

The upload itself is the `pypi` job at the end of `.github/workflows/release.yml`. It runs after the
GitHub release, uploads the same wheel and sdist that were installed on three systems, and checks nothing
out (so the SHA-256 checkout does not matter there). It also uploads signed attestations of where the files
were built. Without the trusted publisher, the job fails and nothing reaches PyPI.

## Each release

1. **Pick the version.** Versions on PyPI can never be reused, even after a file is deleted. The first
   upload should be `0.1.0` (0.x versions are GitHub pre-releases until 1.0).
2. **Open a pull request** that sets the version in both `pyproject.toml` and `src/codeithax/__init__.py`
   (`__version__`, which the `--version` flag and the server report; `check_wheel.py` refuses a build where
   they differ), and updates the README's status note if it names the version.

   Run `scripts/build_release.sh v<version>` on the branch; it must end with "publishable build".
3. **Merge it**, then tag the merge commit on `main` and push the tag:

   ```bash
   git fetch origin main
   git tag -a v0.1.0 -m "Code-Ithax 0.1.0" origin/main
   git push origin v0.1.0
   ```

   The workflow refuses a tag whose commit is not on `main` or that does not match the version. Tag right
   after the merge, and approve the upload as soon as it waits: from the merge until the upload, the README
   on `main` names a version that PyPI does not have yet. Anyone who needs it sooner builds it from a clone
   (`docs/guides/first-run.md`, *Build from a clone*).
4. **Approve the upload** when the `pypi` job waits for you (*Actions → release → Review deployments*).
5. **Check it as a user would**, in a fresh shell:

   ```bash
   uv tool install code-ithax==0.1.0
   codeithax doctor
   ```

   and read <https://pypi.org/project/code-ithax/>: the screenshot shows and the links open.

### By hand

If the upload job cannot be used, the owner can upload the files of a GitHub release by hand with a token scoped
to the project (create it on PyPI under *Account settings → API tokens*; never commit or paste it):

```bash
gh release download v0.1.0 --repo Gravelaw/Code-Ithax --dir dist --pattern 'code_ithax-*'
UV_PUBLISH_TOKEN=pypi-… uv publish dist/*
```

The very first upload cannot use a project-scoped token (the project does not exist yet); use the
trusted publisher, or an account-wide token once and replace it with a project-scoped one.

### If a release is broken

Yank it on PyPI (*Manage → Releases → Options → Yank*): installers skip it unless it is pinned, and
nothing is deleted. Fix forward with the next patch version.

## The notebook package

`codeithax-jupyter`, the extension for JupyterLab 4 and Notebook 7 in `jupyter/`, is a second package with its own
version in `jupyter/pyproject.toml`. Build and check it at any time, without publishing anything:

```bash
scripts/build_jupyter.sh             # dist-jupyter/codeithax_jupyter-<version>-py3-none-any.whl and .tar.gz
uvx twine check dist-jupyter/*
```

`scripts/check_wheel.py --jupyter` refuses a build that JupyterLab could not load: no panel page, no server
configuration, a JupyterLab extension that is missing, not built or left over from an earlier build, or a
description or links PyPI would show wrong. Both files install in a clean environment and JupyterLab 4.5 lists both
extensions as enabled (checked by hand, 2026-12-23).

To publish it, the owner adds a second pending publisher on PyPI, with the project name `codeithax-jupyter` and
the rest as above, and `release.yml` needs a build and an upload step for `dist-jupyter/` (a `.github` change).
Release it after `codeithax`, because it starts the server that `codeithax` installs. Until then it installs from a
clone with `pip install ./jupyter`.

## Not covered yet

- The VS Code extension goes to the Marketplace and Open VSX, not PyPI. Its package is named `codeithax`
  (ID `codeithax.codeithax`, ADR-60 addendum 6). `pnpm --filter codeithax package` (a pinned
  `@vscode/vsce`) builds `web/packages/vscode/codeithax.vsix` after `pnpm --filter codeithax build`, and
  every CI run keeps it as the `codeithax-vsix` artifact. Publishing it needs the `codeithax` publisher on
  the Marketplace and a namespace on Open VSX.
