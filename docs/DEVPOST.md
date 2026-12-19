# WaterPulse: Devpost submission text

**Tagline:** Predict which rural water pumps are broken today, plan the repairs that help the most people, and pay local mechanics only when the community confirms water flows.

## Inspiration
Around a quarter of rural hand pumps in sub-Saharan Africa are broken at any given time. The data to fix this already exists: governments and NGOs have mapped 440,266 water points in the open Water Point Data Exchange. But when we queried it, **93% of the records were more than five years old.** District water officers repair blind, so families, mostly women and girls, walk hours for unsafe water while a fixable pump sits nearby.

## What it does
- **Predicts** each pump's chance of being broken today, using machine learning on 411k real inspections. Tested on held-out districts, 80% of flagged pumps really were broken (3.55× better than random).
- **Prioritises** districts and pumps by the number of people who would regain water, flags working pumps to **service before they fail**, and prints a one-page **district action sheet** for offices that plan on paper.
- **Cuts wasted field visits by 72%**: finding 100 broken pumps takes about 125 targeted visits instead of 445 random ones. *Smart inspection* sends surveyors to the pumps where the model is least sure, so every visit teaches the most.
- **Plans** a mechanic's one-day repair trip (an orienteering problem) to restore water to the most people within a driving budget.
- **Collects reports** from the web (offline-first), plain SMS and a **USSD menu** on any basic phone (EN/FR/SW), and KoboToolbox/ODK forms.
- **Mobilises people:** every broken pump becomes a job on the Fix-It Board. Volunteers join, local mechanics earn, sponsors pledge, and **money is released only after two independent community members confirm the fix**, backed by photo evidence (with metadata stripped for privacy) and GPS proximity checks. A public ledger records everything.
- **Integrates openly:** REST API, signed webhooks, CSV/GeoJSON, and a WPdx-standard export that sends fresh observations back to the global dataset.

## How we built it
Python, pandas and scikit-learn (HistGradientBoosting, BallTree spatial features) for the model. FastAPI with SQLite for the API. Vanilla JS, Leaflet and OpenStreetMap for an offline-capable web app with no build step. Everything is MIT-licensed and needs no API keys.

## Challenges
- **Data leakage:** several WPdx columns are calculated *after* a pump's status is known. Leaving them in gives a fake 99% accuracy, so we found them and removed them.
- **Honest validation:** random train/test splits flatter spatial models, so we held out entire districts.
- **Honest impact numbers:** WPdx population counts overlap between nearby pumps, so we capped people per repair at each pump's design capacity.
- **Trust:** paying for repairs invites fraud. We designed an independent-verification flow: team members can't verify their own work or fund their own job, each person votes once, a dispute sends the job back, GPS must be near the pump, and photos are kept as evidence.
- **Reaching people without smartphones:** USSD and SMS menus in three languages, and a printable sheet for district offices.

## Accomplishments
A working end-to-end system on real data at full scale (440k points, 19 countries). It has 30 automated tests plus a browser test of the whole loop, from report to verified payout, all running in GitHub Actions CI.

## What we learned
The bottleneck in water access often isn't building new pumps. It's knowing which existing ones are broken, and getting the right mechanic, parts and money to them.

## What's next
OTP phone verification, verifier reputation, SMS alerts to pump minders for preventive maintenance, mobile-money payout plugins, more languages, and pilots with district water offices.

## Built with
python · scikit-learn · pandas · fastapi · sqlite · leaflet · openstreetmap · javascript · koboToolbox · sms · ussd · playwright · github-actions
