PY=.venv/bin/python

setup:            ## create venv + install deps + build database from committed data
	python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && $(PY) pipeline/load_db.py

data:             ## re-download all 440k water points from WPdx (no API key)
	$(PY) pipeline/fetch_data.py

train:            ## retrain the model and rescore every point, then reload the database
	$(PY) pipeline/train.py && $(PY) pipeline/load_db.py

run:              ## start the app on http://localhost:8000
	.venv/bin/uvicorn server.main:app --reload --port 8000

test:             ## unit + API tests (browser test is skipped unless Playwright is installed)
	.venv/bin/pytest -q

e2e:              ## browser end-to-end test (installs Playwright + Chromium)
	.venv/bin/pip install -r requirements-dev.txt && .venv/bin/playwright install chromium && .venv/bin/pytest -q tests/e2e

demo:             ## record the demo video to docs/demo/waterpulse-demo.mp4 (needs ffmpeg; narrated if PIPER= and VOICE= are set)
	rm -rf /tmp/waterpulse-demo.db* /tmp/waterpulse-demo-uploads && cp data/waterpulse.db /tmp/waterpulse-demo.db; \
	WATERPULSE_DB=/tmp/waterpulse-demo.db WATERPULSE_UPLOADS=/tmp/waterpulse-demo-uploads \
	  .venv/bin/uvicorn server.main:app --port 8767 & PID=$$!; sleep 4; \
	.venv/bin/python docs/record_demo.py http://localhost:8767 docs/demo $(if $(PIPER),--piper $(PIPER) --voice $(VOICE)); kill $$PID

site:             ## build the static project website from the real data into _site/ (GitHub Pages)
	$(PY) pipeline/build_site.py && echo "preview: python3 -m http.server -d _site 8790"

.PHONY: setup data train run test e2e demo site
