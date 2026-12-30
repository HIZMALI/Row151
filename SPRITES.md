# Private Sprites 2 rehearsal

Use a dedicated, existing [Sprites 2](https://docs.fly.io/sprites/quickstart) machine. The read-only service requires the exact approved sample at `Row151/Input/course-pack.json` in Box. The Box account grant and the [connector policy](https://docs.fly.io/sprites/sprites-2/connectors) determine what the connection can access. The app restricts its own reads to the approved file. That check does not narrow the account grant. Use a dedicated demo account containing only this app’s practice file. The web service needs read access only. It requires no uploads or output folder.

## Before installing

With an already authorized flyctl (tested with v0.5.44), check the intended organization, Sprite URL, private access, service ownership, monthly spending limit and connector. Keep raw CLI responses private. The variables below stand for values selected by the operator.

```sh
fly version
fly sprites info -o "$ORG" "$SPRITE"
fly sprites spend-limit -o "$ORG" "$SPRITE"
fly sprites services list -o "$ORG" -s "$SPRITE"
fly sprites services status -o "$ORG" -s "$SPRITE" http
fly sprites connectors find box -o "$ORG" -s "$SPRITE"
```

Stop if the target is wrong, access is public, the limit is exhausted or a different application owns the endpoint. Confirm that the connector is already connected. A default HTTP endpoint can have no process. Confirm there is no listener on 8080 before the first registration. Reuse a healthy release. Never run a second copy.

## Build and verify a release

Run these locally with your development environment active.

```sh
python -m pytest -q
python -m scripts.package_runtime
```

The packager uses the current tested working files. It validates an explicit list, preserves the sample bytes and fixes shell line endings in the archive. Save the returned digest. Send only `.tools/private-runtime.tar` using the private Fly CLI. Extract as the service user in an empty, user-owned project release directory. Verify the archive digest before extraction and the sample bytes after extraction. Preserve the previous release and private SQLite state.

Inside that release on the Sprite, use

```sh
bash scripts/setup-sprite.sh --read-only
```

This installs production dependencies in the release venv and runs an independent live check. It requires a connected [Box gateway](https://docs.fly.io/sprites/sprites-2/connectors) with an unambiguous read path. The reader validates folder membership, names, types and parent IDs, then checks both the original bytes and the JSON content. The snippet is data only. No Box token, external redirect, write route or output folder is needed. Failure to verify the exact bytes blocks acceptance even if the JSON matches.

## Register the private service once

Set `RELEASE` to the absolute, verified Sprite release directory. From the authorized workstation use this only for an unused default endpoint or an approved replacement of this project.

```sh
fly sprites services register -o "$ORG" -s "$SPRITE" http --port 8080 --protocol http --cwd "$RELEASE" -- bash "$RELEASE/scripts/serve-sprite.sh" --read-only
```

The launcher resolves the exact path on startup, sets the numeric input ID in memory, removes the output folder setting and starts one worker on 0.0.0.0:8080. Each refresh verifies the path against the pinned file. Ordinary requests reuse the verified snapshot for two minutes. On failure, the reader waits 20 seconds before the next on-demand refresh. Selections and test set downloads use only the in-memory snapshot. The app distinguishes a previously verified Box copy from a local fallback. If the ID changes, revalidate the replacement before restarting the service. Keep the [service URL private](https://docs.fly.io/sprites/concepts/services).

Run this inside the same Sprite release after registration.

```sh
.venv/bin/python -m scripts.verify_sprite --service --read-only --save
```

The verifier uses the application adapter, then exercises the Sprite's loopback HTTP service. It sends POST requests to the application for single searches, test selections and combined downloads. Box requests use GET exclusively. The optional `--save` flag stores three single proofs, the full test set, a copy without the cutoff row and a sanitized result in `.checks/`. Confirm the first preview after a clean start reports `fresh`. Later reads may show `cached` at the same verification time. A local fallback or stale snapshot fails live acceptance. Transfer those files privately for independent SQLite replay. Check anonymous HTTPS requests separately.

## Instructor workflow and rollback

The following checks belong only to the private administrator workflow. The full preflight without `--read-only` still requires private `ROW151_BOX_FILE` and `ROW151_PROOFS_FOLDER` settings, an explicit supported upload route and a separate **Proofs** folder. Do not pass the folder to the web process. Missing upload information blocks export. Never guess a route. The [private CLI](README.md#private-instructor-commands) requires approval, rechecks the source, reconciles retries by name and verifies stored bytes after upload. Live export is outside the read-only rehearsal and has not been verified here.

To roll back, restore the prior reviewed service definition and release path. For a first installation on a previously empty endpoint, stop only this project's process with `fly sprites services stop -o "$ORG" -s "$SPRITE" http` before restoring the prior endpoint. Keep private state and Box data intact.
