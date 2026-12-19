# Premier League Pick'em

A page that ranks your friends by the combined points of their three Premier League teams, shows how the standings have moved over the season, and includes the full league table. It rebuilds itself every morning on GitHub and is served from a link anyone can open on a phone, no login needed.

Players are shown by initials. Picks live in `picks.json`.

## One-time setup (about 15 minutes)

**1. Get a free API key**
Register at https://www.football-data.org/client/register. The key arrives by email. The free tier includes the Premier League.

**2. Create a public GitHub repository**
On github.com, click New repository, name it (for example `pickem`), choose **Public** (free GitHub Pages needs this), and create it.

**3. Upload these files**
Use "Add file" > "Upload files" and drop in everything from this folder: `update.py`, `template.html`, `picks.json`, `history.json`, `requirements.txt`, `test_build.py`, `.gitignore` and `README.md`.

The workflow file lives in a hidden folder that some computers won't show you. The easy way to add it: "Add file" > "Create new file", type `.github/workflows/update.yml` in the name box (typing the slashes makes the folders), paste in the contents of `update.yml`, and commit.

The branch must be called `main`, which is the default.

**4. Add your API key as a secret**
Settings > Secrets and variables > Actions > New repository secret.
Name: `FOOTBALL_DATA_API_KEY`. Value: your key.
The key stays hidden. It never appears in the code or on the page.

**5. Turn on Pages**
Settings > Pages > Source: **GitHub Actions**.

**6. Run it once**
Actions tab > "Update standings" > Run workflow. After a minute or two it finishes, and the link is at the bottom of the "deploy" step. It looks like `https://<your-username>.github.io/<repo-name>/`. Share that link.

From then on it rebuilds itself at 12:00 UTC every day (6 a.m. US Central in winter, 7 a.m. in summer). GitHub can start scheduled jobs a few minutes late.

## Changing picks

Edit `picks.json` on GitHub (pencil icon) and commit. The page rebuilds on its own. Team names are matched loosely ("Brighton", "Man City" and "Manchester City" all work). If a name can't be matched, the run fails and the Actions log lists every team name the API uses. Until it is fixed, the previous page stays up.

## How the graph gets its history

Each run asks the API for every finished match this season and replays them day by day, so the graph covers the whole season from the first week. If the free plan ever refuses that request, the page falls back to saving one snapshot a day in `history.json`, and the graph then starts from the first day it ran.

The leaderboard always uses the official league table, so points deductions are counted. If the replayed match results ever disagree with the table, the log shows a warning.

## Running it on your own computer

```
pip install -r requirements.txt
FOOTBALL_DATA_API_KEY=your_key python update.py
```
Open `site/index.html`. `python test_build.py` runs a self-check against made-up data and needs no key or internet.

## If something goes wrong

- **The run fails with "403" or "429"**: wrong key, or too many requests. The free plan allows 10 a minute and this uses 2 per run.
- **The graph says it could not load**: the page loads the chart library from the jsDelivr CDN, so it needs an internet connection. The standings above it still work.
- **The daily run stopped**: GitHub can pause scheduled jobs on repositories with no activity for a long time. Open the Actions tab and click "Enable workflow", or run it by hand.
- **The "Save today's snapshot" step fails**: Settings > Actions > General > Workflow permissions, choose "Read and write permissions".
