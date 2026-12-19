# 3-minute demo video script

**Fastest option:** `make demo` records a captioned 2:40 video of exactly this flow to `docs/demo/waterpulse-demo.mp4`. Upload it as is, or record the narration below over it.

**Recording it yourself:** when verifying, untick "Attach my location". You aren't at the pump, so the app would correctly reject your GPS position.

**Setup before recording:** run `make run` and open http://localhost:8000. Use a fresh database (`rm data/waterpulse.db*; .venv/bin/python pipeline/load_db.py`). Open a second browser window in private mode for the community verifier.

| Time | Screen | Say |
|---|---|---|
| 0:00–0:20 | Map, zoomed out over Africa | "Governments have mapped 440,000 rural water points in 19 countries, and that data is public. But 93% of these records haven't been checked in over five years. Nobody knows which pumps work today, so repairs happen by guesswork." |
| 0:20–0:45 | Pick **Uganda**, then click **Northern**, then **Arua** | "WaterPulse uses machine learning trained on 411,000 real inspections to predict which pumps are broken *now*. Red means likely broken. This list tells a district officer where to act first: in Arua, nearly 100,000 people rely on water points that are likely broken." |
| 0:45–1:05 | **Impact** tab, model card | "We tested it on whole districts the model never saw. 80% of the pumps it flags really are broken, 3.5 times better than random inspection. The biggest signal is whether neighbouring pumps have failed." |
| 1:05–1:30 | **Plan trip**: click near Arua, set 150 km, click **Plan the trip** | "A mechanic has one motorbike and one day. WaterPulse solves the routing problem and picks the six repairs that bring water back to the most people, with the route drawn on the map. Download it as a trip sheet." |
| 1:30–1:50 | **Report** tab, then show the SMS card | "Anyone can update the data. A villager with a ten-dollar phone texts BROKEN plus the pump number, in English, French or Swahili. It works offline too. Every broken report opens a repair job automatically." |
| 1:50–2:30 | **Join** as Amina (paid mechanic), open the job on the **Fix-It Board**, join as lead mechanic. In the private window, pledge $120 as "Rotary Club". Mark the job complete. | "Here's how fixing it works. Local mechanics can earn; volunteers can give their time; sponsors pledge to a specific pump. Money is *not* released when the mechanic says it's done…" |
| 2:30–2:45 | Private window: two verifications ("Teacher Grace", "Pastor John"), then the 🎉 toast. Show Amina's profile: Earned $120 | "…only when two community members outside the team confirm water is flowing. Then the map updates, the payment is released, and everything is recorded on a public ledger." |
| 2:45–3:00 | **Integrations** tab, then flash `/docs` | "It's 100% open source, with no API keys. It has an open API, webhooks, KoboToolbox forms, and exports back to the global water dataset, so the data improves every time someone uses it. WaterPulse: find it, fix it, prove it." |
