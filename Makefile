PY ?= python3

.PHONY: run test sync docker-up docker-down worker capture har list-har clean

run:            ## start the GUI/API (mocks work immediately)
	$(PY) -m app.server

worker:         ## start the Playwright worker locally (needs playwright installed)
	$(PY) -m app.browser.worker

test:           ## run the stdlib unittest suite
	$(PY) -m unittest discover -s tests -v

sync:           ## refresh the provider catalog from AI Hub Config Data
	$(PY) scripts/sync_catalog.py

capture:        ## record a provider + auto-build adapter: make capture URL=https://... NAME=Foo
	$(PY) scripts/capture.py --url "$(URL)" --name "$(NAME)"

har:            ## convert a DevTools HAR: make har FILE=capture.har NAME=Foo
	$(PY) scripts/har_to_adapter.py "$(FILE)" --name "$(NAME)"

list-har:       ## list candidate requests in a HAR: make list-har FILE=capture.har
	$(PY) scripts/har_to_adapter.py "$(FILE)" --list

docker-up:      ## build + run app + browser worker
	docker compose up --build

docker-down:
	docker compose down

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
