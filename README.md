# Row 151

*I test my SQL assignments before they test my students.*

[Try Row 151](https://row151-hackmas-catef.sprites.app/) · No sign-in required.

I use Row 151 to check my SQL assignments before I hand them out. On a Fly.io Sprite, it reads a fictional class from Box, tries one-row changes and gives me a SQLite script I can run from scratch.

1. In **Student roster**, three queries agree on 150 students. Choose **Find the missing test**. Student 151 submits nothing. One query drops the student and another counts a submission that never happened.
2. Choose **Build a test set for all 3 assignments** to expose four known mistakes across the roster, repeat scores and score cutoff.
3. Clear **Add a score of exactly 60**. The test now misses the **Above 60** mistake. Restore the row or open **Why these rows?** to inspect the original search.

**Download test set** saves the verified selection as `row151-test-set.sql`. Run it once in an empty SQLite database to see all seven queries before and after the selected inserts. This instructor file contains intentionally incorrect SQL. Keep it separate from student materials. **Back to assignment** returns to your single result and its **Download proof** link.

## Run locally

Requires Python 3.11+ with SQLite. From the repository root in PowerShell run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m row151
```

Open [127.0.0.1:8080](http://127.0.0.1:8080/). One Uvicorn worker serves the API and local assets. No account, model, network provider or background polling is needed. **Undo** reloads the original data. **Run again** repeats the search. Open the downloaded `proof.sql` in an empty SQLite database and execute the entire script once.

## Scope

The agent compares multisets of rows for versioned SQLite templates. It separates existing failures from hidden ones, tries up to 32 single-row inserts for up to 750 ms, and rolls back each isolated trial. It keeps the first change exposing the most hidden variants among those tested. A second empty database must reproduce every result from the exported script. “No difference found within this search” leaves equivalence open. There is no student grading or arbitrary SQL input.

The combined search tests up to 32 candidates per round for at most four steps, with a two-second search budget checked between trials. Each step keeps earlier differences and adds as many new ones as the search finds. Changing a checkbox replays the chosen rows in order on a fresh in-memory copy. It never searches for a replacement row. Each selection stays in its own browser tab. An empty selection shows the original measurements and disables download.

The web app accepts only the approved fictional classroom records. The comparison covers four known variants in SQLite. The local demo uses the bundled sample and needs no Box connection. The online demo reads the sample through its Box connector and verifies the bytes and parsed contents. Checkbox changes and downloads of the combined set use the verified snapshot without contacting Box. The web app never writes to Box or the instructor's private database. Source labels distinguish a fresh Box read, a cached read, local use and fallback after failure. One worker refreshes the in-memory copy on demand after two minutes with a 20-second cooldown on failures. The API accepts only a built-in case or a server-issued plan identifier and a short selection mask. It limits request bodies to 256 bytes and shares a budget of 90 requests per minute.

## Private instructor commands

These commands are separate from the online demo. Use the virtual environment's Python. Run each step separately and review the proposed insertion before approval.

```text
python -m row151.cli sync
python -m row151.cli audit roster
python -m row151.cli approve roster
python -m row151.cli export roster
python -m row151.cli recheck roster
```

Substitute `repeat` or `cutoff` for the other assignments. Sync validates the fixed input and records its digest. Audit and recheck read it again, try any accepted rule on current IDs first, and open a fresh review. Approval remembers the rule. Export checks approval, source and report bytes. Local reports go to `.state/Proofs`. The private SQLite database lives under `.state` or `ROW151_STATE` outside the web root. This memory belongs to the instructor and is never exposed to web visitors. Use only fictional records in the supported schema. Recheck requires fresh approval before a later export.

## Local verification

These commands use development packages only on the local machine. Keep the server running in a separate terminal for the browser check.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe sample\verify_examples.py
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m playwright install chromium --only-shell
.\.venv\Scripts\python.exe scripts\browser.py
# Allow the shared one-minute API window to clear between browser runs.
Start-Sleep -Seconds 60
.\.venv\Scripts\python.exe -m scripts.browser_set
```

Set `ROW151_CHROMIUM` to an existing Chromium executable to skip browser installation. These browser checks save local screenshots and downloads under `evidence/04/local/`. They cover keyboard and wheel access to the last SQL explanation, selections in separate tabs, and independent SQLite replay of both complete and partial sets. Automated connector tests use a mock transport. To run your own private instance, see [Sprites 2 and Box](SPRITES.md) for setup and read-only verification.

## Cleanup and prior work

Stop the server with Ctrl+C. Back up private state before moving the state directory aside for a clean start. Local cleanup never removes Box files.

[XData](https://www.cse.iitb.ac.in/infolab/xdata/XData.html) generates SQL test data. [RATest](https://pmc.ncbi.nlm.nih.gov/articles/PMC6684020/) explains query differences with small counterexamples. Row 151 builds on those teaching ideas with a bounded additive search and replayable SQLite proofs. The local Caveat font is distributed under the [SIL Open Font License](row151/static/Caveat-LICENSE.txt).
