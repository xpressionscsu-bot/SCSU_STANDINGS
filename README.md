# Hockey Board (women's and men's)

One site and one set of JSON files for both leagues: the USCHO Division I poll, the WCHA (women)
and NCHC (men) standings, and NCAA player and team stats.

```
site/index.html         poll + standings, with a Women's / Men's switch (reads data.json)
site/stats.html         player and team stats, same switch (reads stats.json)
site/data.json          {generated_at, womens: {poll, standings}, mens: {poll, standings}}
site/stats.json         {generated_at, womens: {ncaa, conference, ...}, mens: {...}}
scraper/scrape_all.py   runs the four scrapers below and merges their results
scraper/womens_scrape.py, mens_scrape.py   poll + standings, one per league
scraper/womens_stats.py,  mens_stats.py    NCAA stats, one per league
scraper/requirements.txt
.github/workflows/update.yml   daily 11 AM Central run + deploy
```

Links: `index.html#mens`, `index.html#womens`, `stats.html#mens`, `stats.html#womens`.

## Set up

1. Create one GitHub repository and upload everything in this folder to `main`.
2. Settings > Pages > Source: **GitHub Actions**.
3. If you set `WCHA_URL` or `NCHC_URL` as repository variables before, add them again here
   (Settings > Secrets and variables > Actions > Variables).
4. Actions > **Update data and deploy site** > Run workflow.

If one league's source fails, that league keeps its last good data (marked stale) and the other
league still updates.
