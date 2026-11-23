# AurralBrainz

AurralBrainz builds the metadata Aurral reads from `data.aurral.org`: static JSON files on R2, plus a search and ID Worker on Cloudflare backed by D1. The [README](README.md) explains what it serves and how the build works. Read it first.

## Where things live

| Place | What it is | How it changes |
|---|---|---|
| This repo (`lklynet/aurralbrainz`, `main`) | The code. The only place it gets edited | Worktrees, commits, push to `main` |
| LXC 202 on the `proxmox` host | The build server for `data.aurral.org`. Runs `deploy/daily.sh` at 05:00 UTC from `/opt/aurral-data` | Only by shipping a commit from `main`. Never edit files there |
| Cloudflare | The `search/` Worker and its three D1 databases | `npx wrangler deploy` from `search/` |

`/opt/aurral-data` on the LXC is a plain copy of the repo, not a git clone. Shipping writes a `REVISION` file there naming the commit it runs.

## Never touch on the LXC

These hold production state. Losing or corrupting them makes the next run re-send millions of files to R2 and D1, which costs real money. Never delete, move, rename, copy over, or open them read-write:

- `/var/lib/aurral-data`: `build.duckdb`, `published.db`, `search-state.db`, `ids.duckdb`
- `/srv/aurral-data`: credentials (`.r2`, `.cf`, `.gotify`), `enrichment.db`, `state/`, `lb/`, `lb-incr/`, `full-*.jsonl`
- `/srv/similarity-lab`
- `/opt/musicbrainz-docker`, the MusicBrainz mirror

The `.py` files and notes loose in `/srv/aurral-data` are old copies from the first build. The live code is in `/opt/aurral-data`.

Don't run build, publish, search, or ID steps by hand, and don't start or stop the timer, unless Lee asks. Reading is always fine:

```sh
ssh proxmox 'pct exec 202 -- journalctl -u aurral-data-daily --no-pager -n 50'
ssh proxmox 'pct exec 202 -- systemctl list-timers aurral-data-daily.timer'
ssh proxmox 'pct exec 202 -- cat /opt/aurral-data/REVISION'
```

## Shipping

Ship only when Lee says to, and only a commit already pushed to `main`. Check the daily run isn't active first, because shipping mid-run swaps code under it:

```sh
ssh proxmox 'pct exec 202 -- systemctl is-active aurral-data-daily.service'
git fetch origin
git archive origin/main | ssh proxmox 'pct exec 202 -- tar -x -C /opt/aurral-data'
git rev-parse origin/main | ssh proxmox 'pct exec 202 -- tee /opt/aurral-data/REVISION'
```

The first command has to print `inactive`. The next 05:00 run uses the new code. Some changes need one more step:

- **Systemd units in `deploy/`.** `ssh proxmox 'pct exec 202 -- sh -c "cp /opt/aurral-data/deploy/aurral-data-daily.* /etc/systemd/system/ && systemctl daemon-reload"'`
- **Python dependencies in `pyproject.toml`.** Install them into `/opt/aurral-data-venv` on the LXC.
- **`search/`.** Deploy the Worker with `npx wrangler deploy` from `search/`. That changes live search right away, unlike the build, so confirm with Lee first.

`git archive` doesn't delete files. If a change removes a file, remove it from `/opt/aurral-data` too.

## Changing the build

- Upload size is what costs money. Anything that changes the bytes of every file, like a format change, new field, or reordered list, rewrites millions of files on the next run. `UPLOAD_LIMIT` holds that run and alerts. Say up front when a change will trip it, so Lee can pick when to run `ALLOW_BULK=1`.
- Aurral reads these files. Adding a field is safe. Renaming or removing one breaks every Aurral install, so change Aurral's reader first.
- Keep output deterministic. The same data has to build the same bytes, or every run re-uploads everything.
- Paths, unit names, the Worker name, and the D1 names still say `aurral-data`. Leave them. Renaming them on the LXC moves the state files.
