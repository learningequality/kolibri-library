# Previewing a channel on local Studio and Kolibri

This is how to look at a channel on your own machine, in local Studio and local Kolibri, before anything goes to production Studio. It works for any chef in this repo.

There are two ways to get a channel into local Studio:

- **Restore a published channel** from production Studio. This only downloads, the same way Kolibri downloads a channel.
- **Run a chef** from this repo against local Studio.

Either way, you publish the channel locally and import it into local Kolibri from `http://localhost:8080`. Nothing here uploads or publishes to studio.learningequality.org, as long as `STUDIO_URL` is set before ricecooker is imported (see [Running a chef](#2b-run-a-chef)).

## 1. Local Studio

Use the [`unstable`](https://github.com/learningequality/studio/tree/unstable) branch and follow [docs/local_dev_docker.md](https://github.com/learningequality/studio/blob/unstable/docs/local_dev_docker.md). Studio needs Python 3.10 and Node 20. Short version, from the Studio repo:

```bash
uv venv --python 3.10
source .venv/bin/activate
uv pip sync requirements.txt requirements-dev.txt
pnpm install

make dcservicesup          # postgres, redis, storage emulator
make devceleryworkers      # in a separate terminal
pnpm run devsetup          # creates a@a.com / a
pnpm run devserver         # http://localhost:8080
```

Sign in at http://localhost:8080/accounts/login/ with `a@a.com` / `a`.

The ricecooker token is on the Settings > Account page of that user. Use this local token, not one from production.

`make` names the compose project after the current git branch. On a detached checkout that name is `studio_HEAD`, which compose rejects (`invalid project name`). Set the name yourself:

```bash
make COMPOSE_PROJECT_NAME=studio_unstable dcservicesup
make COMPOSE_PROJECT_NAME=studio_unstable devceleryworkers
```

## 2a. Restore a published channel

From the Studio repo, with the Studio venv active:

```bash
python contentcuration/manage.py restore_channel \
    <channel id> \
    --download-url https://studio.learningequality.org \
    --editor a@a.com \
    --settings=contentcuration.dev_settings
```

This downloads the published channel database and then every file the channel uses that isn't in local storage yet. Large channels take a while (Open Stax is about 2 GB and took around 8 minutes). It runs in the foreground and doesn't need Celery. It prints `IMPORT COMPLETE` when it's done.

The restored channel is not ready to publish yet:

- The channel has no **language**. Publishing fails with `Channel must have a language set to be published`.
- Every node has **`complete = NULL`**. Publishing fails with `Attempted to publish a channel with an incomplete root node or no resources`. The nodes themselves are fine; the flag was just never written. [studio#5611](https://github.com/learningequality/studio/pull/5611) reworks `restore_channel`, so check there before relying on this workaround.
- Every node has an empty **`source_id`**. If you need the original `source_id`s, compare by `content_id` instead.

Fix the language and the `complete` flag, then publish. Open a Django shell:

```bash
python contentcuration/manage.py shell --settings=contentcuration.dev_settings
```

```python
from contentcuration.models import Channel, ContentNode, User
from contentcuration.utils.publish import publish_channel

channel = Channel.objects.get(pk="<channel id>")
user = User.objects.get(email="a@a.com")

channel.language_id = "en"   # the channel's language
channel.public = True        # optional, only needed to see it in the catalog
channel.save(update_fields=["language", "public"])

for node in ContentNode.objects.filter(tree_id=channel.main_tree.tree_id).iterator():
    errors = node.mark_complete()
    if errors:
        print(node.title, errors)

publish_channel(user.pk, channel.id, version_notes="Local preview", send_email=False)
```

A local publish bumps the version, so a channel restored at version 10 comes back as version 11.

## 2b. Run a chef

Ricecooker reads `STUDIO_URL` when `ricecooker.config` is imported. If it isn't set, ricecooker talks to `https://api.studio.learningequality.org`. Export it in the shell before starting Python, and check it:

```bash
export STUDIO_URL=http://localhost:8080
python -c "import ricecooker.config as c; print(c.DOMAIN)"   # http://localhost:8080
```

Then run the chef from its directory with the local token:

```bash
python sushichef.py -v --token=<local token>
```

When the chef finishes, the new tree is on the channel's **staging** tree, not the main tree. `--deploy` doesn't change that on current Studio: `/api/internal/finish_channel` always puts the chef tree on staging and ignores the `stage` value ricecooker sends. If you also pass `--publish`, Studio tries to publish the main tree, which is still the empty root, and the publish fails with `ChannelIncompleteError` (the change shows "Internal server error").

So deploy it yourself:

1. Open the channel at `http://localhost:8080/en/channels/<channel id>/`. The `/channels/<channel id>/edit` link ricecooker prints is a 404.
2. Go to the staging page (`#/staging`) and click **Deploy channel**.
3. Publish the channel from Studio.

Celery has to be running for the deploy diff and the publish.

## 3. Check the local publish

The channel list in Studio should show the channel as published. Studio serves the published database at `http://localhost:8080/content/databases/<channel id>.sqlite3`.

```bash
curl -sL -o /dev/null -w "%{http_code} %{size_download}\n" \
    http://localhost:8080/content/databases/<channel id>.sqlite3
```

## 4. Local Kolibri

Use the [`develop`](https://github.com/learningequality/kolibri/tree/develop) branch and follow [Getting started](https://kolibri-dev.readthedocs.io/en/develop/getting_started.html). Short version:

```bash
git lfs install
git clone https://github.com/learningequality/kolibri
cd kolibri
git checkout develop
uv sync --group dev --all-packages
pnpm install
pnpm run build
```

Point Kolibri at local Studio and use a separate `KOLIBRI_HOME` so your normal Kolibri data isn't touched. Port 8080 is Studio, so run Kolibri on 8000.

```bash
export KOLIBRI_HOME=~/.kolibrihomes/local-studio
export KOLIBRI_CENTRAL_CONTENT_BASE_URL=http://localhost:8080

kolibri manage provisiondevice \
    --facility "Local preview" \
    --preset informal \
    --superusername devowner \
    --superuserpassword admin123 \
    --language_id en \
    --noinput

kolibri manage importchannel network <channel id>
kolibri manage importcontent network <channel id>

kolibri start --foreground --port=8000
```

If you didn't activate the Kolibri venv, put `uv run` in front of the `kolibri` commands.

The default content server is `https://studio.learningequality.org`, so if `KOLIBRI_CENTRAL_CONTENT_BASE_URL` isn't set, the import comes from production. When it's set, Kolibri logs `Option CENTRAL_CONTENT_BASE_URL in section [Urls] being overridden by environment variable KOLIBRI_CENTRAL_CONTENT_BASE_URL`.

The informal preset lets you open Learn as a guest: http://localhost:8000/en/learn/

- A folder is `/en/learn/#/topics/t/<node id>`. Use the channel id to open the top of the channel.
- A resource is `/en/learn/#/topics/c/<node id>`. `/topics/c/<channel id>` points at the channel root, which is a folder, so Kolibri says it can't render it.

### Importing a new version

After you publish again locally, run `importchannel` and `importcontent` again to get the new version. If Kolibri keeps the old version, this worked on `develop`:

```bash
kolibri manage importchannel network <channel id> --no_upgrade
kolibri manage importchannel network <channel id>
kolibri manage importcontent network <channel id>
```

If it still shows the old version, remove the channel and import it again:

```bash
kolibri manage deletechannel <channel id>
```

## Gotchas

| Problem | Cause | Fix |
|---|---|---|
| `invalid project name "studio_HEAD"` | Detached checkout, compose project named after the branch | `make COMPOSE_PROJECT_NAME=studio_unstable ...` |
| Chef uploads to production Studio | `STUDIO_URL` not set before ricecooker is imported | `export STUDIO_URL=http://localhost:8080` first |
| `--publish` fails after a chef run | `--deploy` still leaves the tree on staging | Deploy from the staging page, then publish |
| `Channel must have a language set to be published` | `restore_channel` doesn't set the channel language | Set `channel.language_id` |
| `incomplete root node or no resources` after restore | `restore_channel` leaves `complete = NULL` ([studio#5611](https://github.com/learningequality/studio/pull/5611)) | Run `mark_complete()` on the nodes |
| `source_id` empty on restored nodes | `restore_channel` doesn't copy `source_id` | Compare by `content_id` |
| Kolibri imports from production | `KOLIBRI_CENTRAL_CONTENT_BASE_URL` not set | Set it to `http://localhost:8080` |
| Re-import keeps the old version | Old channel database still in place | `--no_upgrade` then `importchannel`, or `deletechannel` |
