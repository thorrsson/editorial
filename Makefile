.PHONY: up down build logs admin db-init psql test

up:
	./scripts/docker-up.sh

down:
	./scripts/docker-down.sh

build:
	docker compose build

logs:
	docker compose logs -f app

admin:
	./scripts/bootstrap-admin.sh $(EMAIL)

db-init:
	docker compose exec app ed db init

psql:
	docker compose exec db sh -c 'psql -U "$$POSTGRES_USER" "$$POSTGRES_DB"'

test:
	.venv/bin/python -m pytest
